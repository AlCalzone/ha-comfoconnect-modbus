Here's what we had to fix, grouped by area. It comes from the review fixes on the first core PR and on the follow-ups, mostly the meters/inverters PR.

**Talking to the device**
- When the config flow's test connection fails, close it, in both the config flow and the library's `async_detect()`.
- If that test connection fails during discovery, abort the flow instead of showing an error form.
- The station announces an address on a network of its own that Home Assistant can't reach. Pick an IPv4 address on a subnet Home Assistant is actually connected to.
- Use the serial number as the unique ID, and reject a host that answers with a different serial number. That applies to reconfigure too.
- Probe once which register blocks the firmware serves, and only create entities for those. Older firmware refuses newer blocks.
- If any polled block fails, the whole poll fails. Keep doubtful blocks out of the regular poll.

**Entities and values**
- Only create sensors for hardware that's installed. Don't create one that will always show 0.
- Follow Home Assistant's sign conventions, not the device's. E3/DC reports charging as positive; Home Assistant expects battery power to be positive while discharging.
- Availability means poll succeeded **and** the hardware is still present. Otherwise a removed part shows unknown or 0 W.
- Set `unique_id` once, not inside if/else branches (pylint W7423).
- Use translated exceptions and no `str(err)` placeholders.

**Devices**
- Use `via_device_id`, not the deprecated `via_device`. Use `ChildDeviceInfo` for logical parts of the same physical device, such as the station's own inverter.
- Device names have to stay consistent:
  - Look for new hardware on every poll, not only at setup. That also applies to sensors on the main device.
  - Rename the first part once a second one appears.
  - Keep the numbering across reloads.
- Only mark `dynamic-devices` done if the library can actually find hardware again later.

**Core API changes**
- `async_setup_entry` returns `None`, not a boolean.
- Unload with `async_unload_platforms_or_raise`.
- Tests: `async_get_device` and `registry.devices.values()` are deprecated. Use `async_get_device_by_identifier`, `async_entries_for_config_entry` and `async_entries_for_parent_device`.

**Tests**
- Comment every bare register number with what it holds.
- Keep docstrings to one line, and explain each assertion where it happens.
- Test the transitions: hardware that appears after setup, hardware that disappears, and a reload while a part is absent.
- Keep `translations/en.json` in sync with the strings the code uses. A stale file gives wrong names in tests and in a running Home Assistant. `scripts/check_translations.py` checks it.

**Process**
- One feature per PR, and put a dependency bump in its own PR.
- The library needs a PyPI release built by public CI, plus a git tag for each version.
- Check the brands repo for a custom integration that already uses your domain.
- Only mark a quality scale rule done once it's fully covered. Reviewers check that.
- Each feature also gets a docs PR against `next`. Those PRs all edit the same page and `ha_platforms` list, so expect merge conflicts and merge `next` in rather than rebasing.