"""Exercise registered Hermes handlers with fictional Photon events and temporary schedules."""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

import household_plugin


PHONE = "+12025550123"
OTHER_PHONE = "+12025550124"


class SDKRecorder:
    def __init__(self):
        self.tools = {}
        self.hooks = {}

    def register_tool(self, **tool):
        self.tools[tool["name"]] = tool

    def register_hook(self, name, handler):
        self.hooks[name] = handler


class PluginTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        shutil.copytree("config.example", self.root, dirs_exist_ok=True)
        (self.root / "data").mkdir()
        self.pilot = self.root / "data/pilot.yaml"
        self.write_pilot(enabled=True, target=PHONE)
        stack.enter_context(patch.dict(os.environ, HOUSEHOLD_ROOT=str(self.root)))
        self.event = self.photon_event()
        stack.enter_context(patch.object(household_plugin, "_current_event", side_effect=lambda: self.event))
        self.sdk = SDKRecorder()
        household_plugin.register(self.sdk)

    def test_safe_diagnostic(self):
        self.event = None
        self.assertEqual(household_plugin._denial_stage(), 'no_event')
        self.event = self.photon_event()
        self.event.raw_message = None
        self.assertEqual(household_plugin._denial_stage(), 'missing_proof')

    def write_pilot(self, **config):
        self.pilot.write_text(yaml.safe_dump(config))

    def photon_event(self):
        return SimpleNamespace(
            source=SimpleNamespace(platform=SimpleNamespace(value="photon"), chat_type="dm",
                                   chat_id=f"any;-;{PHONE}", user_id=PHONE, profile=None,
                                   thread_id=None, is_bot=False, delivered_via_upstream_relay=False,
                                   detached_route=None, shared_session=False),
            message_id="fictional-message", timestamp=datetime(2027, 3, 2, tzinfo=timezone.utc),
            user_id=None, internal=False, allow_gateway_control=True, inherit_channel_pin=False,
            voice_consult=False, turn_origin=lambda: None,
            raw_message={"messageId": "fictional-message", "sender": {"id": PHONE},
                         "space": {"id": f"any;-;{PHONE}", "type": "dm", "phone": PHONE},
                         "content": {"type": "text"}},
        )

    def call(self, action, args=None, **kwargs):
        return json.loads(self.sdk.tools[f"household_{action}"]["handler"](args or {}, **kwargs))

    def lookup(self):
        return self.call("outstanding", {"start": "2027-03-01", "end": "2027-03-10"})

    def test_manifest_and_narrow_schemas(self):
        manifest = yaml.safe_load(Path("household_plugin/plugin.yaml").read_text())
        self.assertEqual(set(manifest["provides_tools"]), set(self.sdk.tools))
        self.assertEqual(len(self.sdk.tools), 7)
        for tool in self.sdk.tools.values():
            self.assertEqual(tool["default_platforms"], ("photon",))
            params = tool["schema"]["parameters"]
            self.assertFalse(params["additionalProperties"])
            self.assertTrue({"actor", "root", "target"}.isdisjoint(params["properties"]))

    def test_cycle_move_outstanding_first_completion_and_reopen(self):
        cycle = {"item_id": "dues", "cycle": "2027-02-28"}
        self.assertIn({"id": "dues", "name": "Club dues", "cycle": "2027-02-28",
                       "due": "2027-03-02"}, self.lookup()["items"])
        db = self.root / "data/household.sqlite3"
        self.assertFalse(db.exists())
        self.assertIn("error", self.call("complete", {**cycle, "cycle": "2027-02-27", "method": "paid"}))
        self.assertIn("error", self.call("complete", {**cycle, "method": "done"}))
        self.assertIn("error", self.call("complete", {**cycle, "method": "promised"}))
        self.assertIn("error", self.call("complete", {**cycle, "method": "paid", "actor": "taylor"}))
        self.assertFalse(db.exists())
        self.assertEqual(self.call("complete", {**cycle, "method": "scheduled"}, actor="taylor")["status"],
                         "completed")
        self.assertEqual(self.call("complete", {**cycle, "method": "paid"})["status"], "already_completed")
        self.assertEqual([row["id"] for row in self.lookup()["items"]], ["class"])
        self.assertEqual(self.call("reopen", cycle)["status"], "reopened")
        with sqlite3.connect(db) as connection:
            self.assertEqual(connection.execute(
                "SELECT actor, action, method FROM completion_events ORDER BY id"
            ).fetchall(), [("alex", "complete", "scheduled"), ("alex", "reopen", None)])
        self.assertEqual(self.lookup()["items"][0]["cycle"], cycle["cycle"])

    def test_add_rename_move_and_retire(self):
        item = self.call("add", {"name": "Mailbox check", "kind": "task",
                                 "start": "2027-03-01", "repeat": "weekly"})["id"]
        self.assertEqual(self.call("rename", {"item_id": item, "name": "Check mail"})["id"], item)
        move = {"item_id": item, "cycle": "2027-03-01", "due": "2027-03-05"}
        self.assertEqual(self.call("move", move)["status"], "moved")
        rows = [row for row in self.lookup()["items"] if row["id"] == item]
        self.assertEqual([(row["name"], row["cycle"], row["due"]) for row in rows],
                         [("Check mail", "2027-03-01", "2027-03-05"),
                          ("Check mail", "2027-03-08", "2027-03-08")])
        self.assertEqual(self.call("retire", {"item_id": item, "effective": "2027-03-08"})["status"],
                         "retired")
        self.assertEqual([row["cycle"] for row in self.lookup()["items"] if row["id"] == item],
                         ["2027-03-01"])

    def test_missing_mismatched_and_untrusted_events_fail_closed(self):
        for mutate in (
            lambda: setattr(self, "event", None),
            lambda: setattr(self.event.source.platform, "value", "local"),
            lambda: setattr(self.event.source, "chat_type", "group"),
            lambda: setattr(self.event.source, "chat_id", OTHER_PHONE),
            lambda: setattr(self.event.source, "user_id", OTHER_PHONE),
            lambda: setattr(self.event, "user_id", ""),
            lambda: setattr(self.event, "internal", True),
            lambda: setattr(self.event.source, "is_bot", True),
            lambda: setattr(self.event.source, "delivered_via_upstream_relay", True),
            lambda: setattr(self.event, "turn_origin", lambda: "cron"),
            lambda: setattr(self.event, "raw_message", None),
            lambda: self.event.raw_message.pop("sender"),
            lambda: self.event.raw_message["space"].pop("type"),
            lambda: self.event.raw_message["sender"].update(id=OTHER_PHONE),
            lambda: self.event.raw_message["space"].update(phone='invalid'),
        ):
            self.event = self.photon_event()
            mutate()
            self.assertEqual(self.lookup()["error"], "access_denied")
        self.assertFalse((self.root / "data/household.sqlite3").exists())

    def test_proof_diagnostics_do_not_authorize_changed_turns(self):
        gate = household_plugin._PhotonIngress()
        self.assertEqual(gate.stage(), 'no_capture')
        gate.capture(event=self.event)
        self.event.raw_message = None
        self.event.source.profile = 'different'
        self.assertIsNone(gate.phone())
        self.assertEqual(gate.stage(), 'changed_profile')

    def test_transport_line_is_not_sender(self):
        for line in ('shared', OTHER_PHONE):
            self.event = self.photon_event()
            self.event.raw_message['space']['phone'] = line
            self.assertIn('items', self.lookup())
            self.sdk.hooks['pre_gateway_dispatch'](event=self.event)
            self.event.raw_message = None
            self.assertIn('items', self.lookup())
            self.event = self.photon_event()
            self.event.raw_message['space']['phone'] = line
            self.event.raw_message['sender']['id'] = OTHER_PHONE
            self.assertEqual(self.lookup()['error'], 'access_denied')

    def test_sender_mismatch_diagnostics(self):
        for field, attr, value, expected in [('sender','id',None,'sender_missing'), ('sender','id',OTHER_PHONE,'sender_id'), ('space','phone','invalid','space_phone'), ('space','type','group','space_type'), ('content','type','reaction','content_type')]:
            gate = household_plugin._PhotonIngress()
            self.event = self.photon_event()
            self.event.raw_message[field][attr] = value
            gate.capture(event=self.event)
            self.event.raw_message = None
            self.assertIsNone(gate.phone())
            self.assertEqual(gate.stage(),expected)

    def test_queued_event_requires_matching_ingress_proof(self):
        capture = self.sdk.hooks["pre_gateway_dispatch"]
        capture(event=self.event)
        self.event.raw_message = None
        self.assertIn("items", self.lookup())
        self.event.message_id = "different-message"
        self.assertEqual(self.lookup()["error"], "access_denied")
        self.event = self.photon_event()
        self.event.raw_message = None
        self.event.timestamp = datetime(2027, 3, 3, tzinfo=timezone.utc)
        self.assertEqual(self.lookup()["error"], "access_denied")
        self.event = self.photon_event()
        self.event.raw_message = None
        with patch.object(household_plugin, "monotonic", return_value=float("inf")):
            self.assertEqual(self.lookup()["error"], "access_denied")

    def test_pilot_configuration_is_rechecked_and_requires_one_phone_and_member(self):
        self.assertIn("items", self.lookup())
        for config in ({"enabled": False, "target": PHONE}, {"enabled": 1, "target": PHONE},
                       {"enabled": True, "target": [PHONE]}, {"enabled": True, "target": "*"},
                       {"enabled": True, "target": OTHER_PHONE}):
            self.write_pilot(**config)
            self.assertEqual(self.lookup()["error"], "access_denied")
        self.write_pilot(enabled=True, target=PHONE)
        with patch.dict(os.environ, HOUSEHOLD_ROOT="config.example"):
            self.assertEqual(self.lookup()["error"], "access_denied")
        self.pilot.write_text(f'enabled: false\nenabled: true\ntarget: "{PHONE}"\n')
        self.assertEqual(self.lookup()["error"], "access_denied")
        self.write_pilot(enabled=True, target=PHONE)
        (self.root / "members.yaml").write_text("members: [alex, taylor]\ntechnical_contact: outsider\n")
        self.assertEqual(self.lookup()["error"], "access_denied")

    def test_dates_and_relationships_are_validated(self):
        for args in ({"start": "20270301", "end": "2027-03-10"},
                     {"start": "2027-03-10", "end": "2027-03-01"},
                     {"start": "2027-01-01", "end": "2028-01-01"}):
            self.assertEqual(self.call("outstanding", args)["error"], "invalid_arguments")
        self.assertIn("error", self.call("move", {"item_id": "dues", "cycle": "2027-02-27",
                                                 "due": "2027-03-05"}))
        self.assertIn("error", self.call("reopen", {"item_id": "unknown", "cycle": "2027-03-01"}))
