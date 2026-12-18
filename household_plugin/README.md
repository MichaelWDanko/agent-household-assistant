# Household Tracker for Hermes

Hermes calls seven native agent tools to look up outstanding obligations, record or reopen a completion, add an item, rename a series, move one occurrence, or retire a series. The model interprets the conversation and asks for clarification. The handlers validate structured dates, stable item IDs and original cycles. A scheduled payment counts as a completion once the payment is actually scheduled. The plugin does not send messages, schedule delivery, or expose the operator CLI.

## Deployment after approval

1. Use an operator-controlled checkout containing this directory and its sibling modules `preview.py`, `schedule_store.py` and `tracker_state.py`. Ensure PyYAML is available in the gateway's Python environment. Use a dedicated Hermes gateway profile with Photon configured for the pilot phone and `plugins.isolation: in_process`.
2. Make a private copy of [the fictional fixture](../config.example/) for verification. Set the absolute `HOUSEHOLD_ROOT` in the gateway process environment. Set `technical_contact` in that root's `members.yaml` to an existing member ID. The plugin uses this member for both completion and reopen.
3. Create `$HOUSEHOLD_ROOT/data/pilot.yaml` in the private directory. Keep the gate closed during installation. The target is a single quoted E.164 phone number. The number below is fictional.

   ```yaml
   enabled: false
   target: "+12025550123"
   ```

4. Symlink this directory into the gateway profile's user plugin directory as `plugins/household-tracker`. The symlink keeps the sibling tracker modules available. Enable `household-tracker` through `hermes plugins enable household-tracker` in that profile, then start a fresh Photon session with `household_tracker` selected. A service-managed gateway may need a restart to inherit `HOUSEHOLD_ROOT`. See the [Hermes plugin installation guide](https://hermesagent.com/docs/user-guide/features/plugins).
5. With separate approval for a synthetic end-to-end check, enable the pilot gate on the fixture. Verify a read and each write from the bound Photon DM. Include a moved cycle, a scheduled payment, a repeated completion, and a reopen. Verify denial from a second phone, a group and a Hermes local session. Disable the gate after the check. Keep reminder delivery disabled and obtain separate approval before switching to any live household.

The phone binding is checked on every call. Spectrum’s `space.phone` selects a transport line, not the sender. Never authorize from that field alone. A real Photon sender and its DM address must both match the configured phone. Hermes strips raw transport fields when queueing durable turns, so the pre-dispatch hook retains a bounded, in-process proof keyed to the profile, exact route, sender, message and timestamp. A queued turn whose proof expired after 15 minutes, was evicted, or was lost during restart is denied. Text and threaded text replies are supported. Email handles, groups, forwarded relay traffic, calls without a bound event, and Photon deliveries whose adapter only inferred the sender are denied. The local binding file and gateway environment must be controlled by the operator. Unrestricted shell or file tools running with access to the same files can bypass the plugin's boundary and should be excluded from the pilot profile.

Lookup uses an inclusive, at most 90-day due-date window and returns both the due date and original cycle. Preserve the stable ID and original cycle for a later reopen because completed occurrences disappear from outstanding results. Retirement excludes cycles starting on or after the effective date. Moving a series requires a recurrence-edit workflow beyond this pilot.

## Compatibility and verification

The installed Hermes SDK at `bfc3c81caa2` exposes public tool registration and the pre-dispatch hook, but the active `MessageEvent` is available through the private `gateway.session_context._SESSION_TURN_EVENT` context variable. Revalidate event binding and ingress proof after Hermes upgrades. A separately hosted plugin process cannot see the gateway's task-local event. Hermes' catalog validator warns about the private import, so catalog submission would require a supported event API or a review of that dependency.

Run `python3 -m unittest discover -s checks` in a Python environment with PyYAML. Tests use fictional data and temporary directories. Hermes Plugin Doctor can verify registration in a disposable profile. Registration and synthetic dispatch leave the real gateway, model behavior, and provider sender metadata unverified. Those checks require the approved Photon pilot described above.
