# Extron AV Integration for Home Assistant

Control and monitor Extron AV devices including CrossPoint / MAV Plus matrix switchers and presentation scalers from Home Assistant, with two-way status:
changes made in the integration or on a device's front panel, its web page or another controller,
are synchronised in real time.
Included with the integration is a custom-built dashboard card for switchers and matrices.

<img width="1762" alt="Extron-panel-dashboard-card" src="https://github.com/user-attachments/assets/36d21f10-d8ca-498a-8960-de057edf1d04" />

> **Status:** Written from live probes and real-world tests of several Extron devices including an **Extron MAV
> Plus 2424 AV** (firmware 2.03, Ethernet), an **Extron MAV Plus 1616**
> (firmware 1.06, serial port through an Ethernet to serial bridge) an
> **Extron IN1508** (firmware 2.25, serial through a bridge), an **Extron DSC 301 HD** scaler and an **Extron DXP 88 HDMI**. Other devices of the same type that use the same instruction sets are expected to work, but have not been tested.

## What you get

Depending on the features your device supports, the integration creates one device with one, some or all of:

| Entity | Type | What it does |
| -- | -- | -- |
| Route: *Output* | `select` | Choose one input for the output's **video and audio together**. Shows **Mixed** when they differ. |
| Route: *Output* Video / Route: *Output* Audio | `select` | Choose the input for the output's video, or its audio, on its own. **None** unties it. |
| Mute: *Output* Video / Mute: *Output* Audio | `switch` | Mute or unmute that output's video or audio. |
| Volume: *Output* Audio (default=64) | `number` | Output volume, 0 to 64 (the unit's own scale). |
| Input level: *Input* Audio (default=0) | `number` | Input audio level, -18 to +24 dB. |
| Preset: contents 1 ... 32 | `sensor` | **saved** or **empty**; the preset's name is an attribute. |
| Preset: recall 1 ... 32 | `button` | Recall a saved preset (see [Limitations](#limitations)). |
| Guarded: save preset / Guarded: clear preset 1 ... 32 | `button` | Off by default. Guarded when the preset is already saved (see [Actions](#actions)). See [Presets](#presets). |
| Preset: refresh contents | `button` | Reads what every saved preset holds again, in case one was saved at the front panel and not announced (configuration category). |
| Front panel lock | `select` | Off, Mode 1 or Mode 2 (diagnostic category). |
| Group: *Input* / Group: *Output* | `select` | Off by default. The unit's I/O group (see [Limitations](#limitations)). |
| All outputs | `media_player` | Choose one input (or **None**) for **every** output at once, video and audio. Shows **Mixed** when the outputs differ. |
| Route: all outputs | `select` | The same as the **All outputs** media player, as a drop-down: choose one input (or **None**) for every output, video and audio. Shows **Mixed** when the outputs differ. |
| Mute: all video / Mute: all audio | `switch` | On when every output is muted; turning it on or off mutes or unmutes them all. |
| Routing summary | `sensor` | "24 of 24 outputs routed"; the attributes list every output's video and audio source, and every input's outputs. |
| Clock: sync | `button` | Sets the unit's clock to Home Assistant's local time (configuration category). |
| Clock: time zone | `select` | The unit's offset from GMT, every half hour from -12:00 to +14:00 (configuration category). Choosing one also sets the unit's clock to Home Assistant's local time, because the unit's displayed time moves with the offset. |
| Clock: daylight saving | `select` | Off, North America, Europe or Brazil (configuration category). Choosing one also sets the unit's clock to Home Assistant's local time, because the unit's displayed time moves with the rule. |
| Guarded: 0. Unguard for 10 seconds? | `switch` | Switch on to let the **Guarded:** buttons work. It switches itself off after 10 seconds, or as soon as one guarded action has been carried out (configuration category). See [Actions](#actions). |
| Guarded: reset all mutes | `button` | On by default. Guarded. See [Resets](#resets). |
| Guarded: reset all input levels / Guarded: reset all output volumes | `button` | On by default. Guarded. See [Resets](#resets). |
| Guarded: restore saved EDID and HDCP | `button` | DXP only (configuration category). Guarded. See [EDID](#edid). | 
| Temperature, Fan 1 / 2 speed, voltage rails | `sensor` | Diagnostic. Temperature in °C, fans in rpm. Each unit shows every value it reports and only those (a MAV Plus 1616 reports six, a 2424 reports twelve). |
| Primary / Secondary power supply | `binary_sensor` | Diagnostic. **On means a fault.** Only on units that report them. |
| Clock: unit time | `sensor` | Diagnostic. The unit's date and time, as a date-time (read as Home Assistant's local time, which is what **Clock: sync** writes). |
| Firmware, part number, unit name, IP address, subnet mask, gateway, MAC address, DHCP, time zone offset, daylight saving, open connections, connection timeout, serial port settings, free file space, inputs, outputs, outputs with a source | `sensor` | Diagnostic information, refreshed with each full refresh. |
| Connection | `binary_sensor` | On while the unit is answering; its attributes show the firmware, part number, login level and the latest problem. |
| Status | `sensor` | Diagnostic. The unit's whole state, in its attributes. The dashboard card reads it. |
| EDID: *Input* | `select` | DXP only (configuration category). The EDID the input presents to its source: the display on an output, a factory EDID file, a user slot or a saved profile. See [EDID](#edid). |
| EDID: slot 37 ... 40 | `select` | DXP only (configuration category). What each user slot holds: **Empty**, a saved profile's name or **Custom**. Choose a saved profile to write it to the slot. See [EDID](#edid). |
| EDID: *Input* in use | `sensor` | DXP only. Diagnostic. The EDID the input is using, as the display it describes and its preferred mode. |
| HDCP: *Input* | `switch` | DXP only. Off by default (configuration category). The input's HDCP authorisation: leave it on if the source needs HDCP. |
| Display: *Output* | `sensor` | DXP only. What the unit finds on the output: a live display, a display that is connected but not live, or nothing. |
| Source: *Input* present | `binary_sensor` | DXP only. On while a source is sending a signal to the input. |

Names come from the unit. Audio and video inputs and outputs can each be given
their own names in Home Assistant (see [Names](#names)).

## Install

1. Search for the integration in Marketplace (formerly HACS) and choose **Download**.
2. Restart Home Assistant.
3. Add the integration at **Settings > Devices & services > Add integration > Extron**.

Enter the device's IP address if it is connected to your network via Ethernet (the default port is 23). Leave the password empty if it has
none. If you're connecting a device via an Ethernet to serial bridge then enter the
bridge's IP and the TCP port it forwards to the unit's serial port. For those units tested, the communication configuration for the bridge is 9600
baud, 8 data bits, no parity, 1 stop bit - but check your own device to be certain.

Upon configuration, the integration works out the type of Extron device you've connected (eg a matrix switcher or a presentation scaler), what features are supported and what can be exposed.

## Security

* The unit's Telnet link is **not encrypted** and the password (if you set one)
  is sent in clear text. Use this only on a network you trust.
* The password is kept in Home Assistant's configuration storage.
* **Read-only** (a tick box when you add the unit, changeable with Reconfigure)
  Controls show the unit's state but no changes can be made.
* With full access the integration can change most functions available via the front
  panel, including presets and panel lock. Factory reset, password control and some reset functions are deliberately excluded.

## Route action

`extron.route` ties one input to several named outputs in a single command.
Target the unit's **All outputs** media player and give:

```yaml
action: extron.route
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  input: Blu-ray          # an input name or number, or None
  outputs:                # output names or numbers
    - Lounge
    - Kitchen
  mode: both              # both (default), video or audio
```

Names are not case sensitive. A name that is not recognised gives an error and
nothing gets changed.

## Actions

These are the integration's actions. Every action except the two EDID actions targets the unit's **All outputs** media player.

**Guarded buttons and the confirm option.** The `Guarded:` buttons only work while the **Guarded: 0. Unguard for 10 seconds?** switch is on. The switch turns itself off after 10 seconds, or as soon as one guarded action has been carried out. A button that is guarded shows as unavailable, so an automation or script that presses it is skipped without an error: turn the switch on first, then press the button within 10 seconds.

Actions that do the same jobs as the guarded buttons do not need the switch. Instead they refuse to run unless you also give their confirm option: `confirm: true` for the three resets, or `confirm_overwrite: true` to save over, or clear, a preset that is already saved. If it is left out, or not true, nothing is changed and the message says what the action would have done. These actions skip the guard, so the confirm option is the only safety catch: use them with care, especially `extron.reset_output_volumes`, which sets every output to full volume.

| Action | Confirm option | What it does |
| -- | -- | -- |
| `extron.route` | None | Ties one input to named outputs in one command (`mode`: `both`, `video` or `audio`). See [Route action](#route-action). |
| `extron.recall_preset` | None | Recalls a saved preset, by number or by its description. |
| `extron.store_preset` | `confirm_overwrite`, only if the preset is already saved | Saves the unit's current ties into a preset. |
| `extron.clear_preset` | `confirm_overwrite`, only if the preset is already saved | Erases a saved preset. An empty preset is left alone. |
| `extron.reset_mutes` | `confirm` | Unmutes the video and audio of every output. |
| `extron.reset_input_levels` | `confirm` | Sets every audio input level to 0 dB. |
| `extron.reset_output_volumes` | `confirm` | Sets every output's volume to 64, full volume, which could be suddenly loud. |
| `extron.set_volume` | None | Sets the volume (0 to 64) of one or more outputs. |
| `extron.set_input_level` | None | Sets an input's audio level (-18 to +24 dB). |
| `extron.set_mute` | None | Mutes or unmutes the video, the audio or both of one or more outputs (`mode`: `both`, `video` or `audio`; the default is `audio`). |
| `extron.save_edid_profile` | None | DXP only. Saves an EDID under a name. See [EDID](#edid). |
| `extron.delete_edid_profile` | None | DXP only. Forgets a saved EDID profile. Nothing on the unit changes. See [EDID](#edid). |

Names are not case sensitive. A name that is not recognised gives an error and nothing gets changed. Replace `<your_unit>` in the examples with your unit's name as Home Assistant shows it.

```yaml
# Route (see Route action above)
action: extron.route
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  input: Blu-ray
  outputs: [Lounge, Kitchen]
  mode: both

# Recall a preset (a number or its description)
action: extron.recall_preset
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  preset: "3"

# Save to a preset. confirm_overwrite is only needed if preset 3 is already saved
action: extron.store_preset
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  preset: "3"
  confirm_overwrite: true

# Clear a saved preset. confirm_overwrite is needed if the preset is saved
action: extron.clear_preset
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  preset: "3"
  confirm_overwrite: true

# The three resets (also extron.reset_input_levels and extron.reset_output_volumes)
action: extron.reset_mutes
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  confirm: true

# Volume, input level and mute
action: extron.set_volume
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  outputs: [Lounge]
  volume: 40

action: extron.set_input_level
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  input: Blu-ray
  level: 3

action: extron.set_mute
target:
  entity_id: media_player.<your_unit>_all_outputs
data:
  outputs: [Lounge]
  muted: true
  mode: audio

# DXP EDID profiles: target any EDID select of the DXP
# Give exactly one of output, file or text
action: extron.save_edid_profile
target:
  entity_id: select.<your_unit>_edid_<input>
data:
  name: Living room TV
  output: 1

action: extron.delete_edid_profile
target:
  entity_id: select.<your_unit>_edid_<input>
data:
  name: Living room TV
```

To press a guarded button instead, turn the guard switch on first, then press the button within 10 seconds:

```yaml
- action: switch.turn_on
  target:
    entity_id: switch.<your_unit>_guarded_0_unguard_for_10_seconds
- action: button.press
  target:
    entity_id: button.<your_unit>_guarded_reset_all_mutes
```

## Advanced controls

The input and output **Group:** selects and the **Guarded: save preset** and **Guarded: clear preset** buttons are off by default. **Configure > Settings > Show advanced controls** turns them all on
together; unticking turns them all off again (including any you had switched on by hand).

<img width="1172" alt="Extron-configure-menu" src="https://github.com/user-attachments/assets/ec283cbb-b1d2-4308-afaf-3f7ff2a75540" />

## Resets

* **Guarded: reset all mutes** unmutes the video and audio of every output.
* **Guarded: reset all input levels** sets every audio input level to 0 dB.
* **Guarded: reset all output volumes** sets every output's volume to 64, the top of the
  unit's scale.

Extron devices don't announce resets, so the integration rereads the device after the command is sent to confirm success.

## Presets

Presets store **ties only** (not volume, levels or mutes), as per device front panel behaviour. 
If a selected preset is blank, **Guarded: save preset** acts first time. If a selected preset is filled when you try to save to it, the button is guarded: switch on
**Guarded: 0. Unguard for 10 seconds?** first, then press it within 10 seconds.

**Configure > Preset descriptions** lets you give each preset a description. It is shown on the preset's recall button and contents sensor, and can be used in place of the number in `extron.recall_preset` and `extron.store_preset`. Descriptions are kept in Home Assistant, not on the unit.

<img width="1178" alt="Extron-configure-presets" src="https://github.com/user-attachments/assets/1eea0464-3a85-4d56-9189-d9c69542f885" />

## Names

Open the integration and choose **Configure**. The menu offers **Names**, **Preset descriptions**, **EDID profiles** (DXP only), **Settings**, **About this model** and **Finish** (a presentation scaler has only **Settings**, **About this model** and **Finish**). Every screen has a Back.

**Names** edits four lists, one name per line for every video and audio input and output name. A blank line keeps the default (the unit's name, with "Video" or
"Audio" appended). Names only change what Home Assistant shows - names are not written
to the device. **Settings** sets the integration's full-refresh interval for the device (60 seconds by
default). All settings tested were reported by devices in real time so the full refresh feature acts as a safety net for dropped connections.

If you rename an input on the device itself you'll need to reload the integration to pick up
the new name in Home Assistant.

<img width="1180" alt="Extron-configure-names" src="https://github.com/user-attachments/assets/18f4ea13-a8d4-4007-9228-31f5149c18b2" />

## EDID

Advanced EDID controls are exposed. Each input can be set to an EDID that either matches that of a specified output or explicitly set to a resolution, frequency and audio configuration from one of the device's preset options. In addition, custom EDIDs that have been separately stored on the device can also be recalled.

**Choosing an EDID.** Each input's **EDID: *Input*** select offers the display on each output, the unit's factory EDID files, the four user slots (37 to 40) and every saved profile (shown as **Profile: name**). Choosing a saved profile uses the user slot that already holds it, or writes it to the first empty slot. If all four slots hold something, nothing changes and the message says to replace one on a slot select.

**User slots.** Each **EDID: slot 37 ... 40** select shows what the slot holds: **Empty**, the saved profile it matches, or **Custom**. Choose a saved profile to write it to the slot. If the slot already holds something, the first choice is refused with a message saying what the slot holds. Choose the same profile again within 10 seconds to replace it. The old EDID is kept as a saved profile called **Previous - slot N**. This repeat choice is separate from the guard on the `Guarded:` buttons.

**Saved profiles.** Profiles are kept in Home Assistant, not on the unit. `extron.save_edid_profile` saves one: give a name (up to 40 characters) and exactly one source, which is the display on an output (`output`), an EDID file number 1 to 40 (`file`), or the 256 bytes of an EDID as hex (`text`). `extron.delete_edid_profile` forgets a profile and changes nothing on the unit. Both target any EDID select of the DXP (see [Actions](#actions)). **Configure > EDID profiles** lists the saved profiles with the video modes and audio formats each offers.

**Guarded: restore saved EDID and HDCP.** Puts back the EDID and HDCP settings Home Assistant held before the last reconnect where the unit differed. Use it when "Restore last known configuration on reconnect" is turned off in the device's configuration.

**Restore last known configuration on reconnect.** (Applies to DXP devices after version 0.4.1). If enabled, the integration will restore the device's last known EDID and HDCP settings each time it reconnects, as protection against power failure or memory loss. Turn this off if you configure the device from outside Home Assistant and don't want the integration to override any configuration changes you have made outside of the integration. Applicable devices added prior to 0.4.1 will default this setting to enabled, so as not to break existing behaviour. From 0.4.1 onwards, newly added devices will default to disabled.

## Presentation scaler (tested on an IN1508)

Presentation scalers show entities relevant to their functionality:

| Entity | Type | What it does |
| -- | -- | -- |
| Input | `select` | Choose input 1 to 8 for the output (video and audio together). The unit takes up to about three seconds to switch. |
| Output: resolution / Output: refresh rate | `select` | The output format. Each resolution allows only some refresh rates (50, 60 or 75 Hz); choosing a resolution keeps the rate where the new resolution allows it, otherwise 60 Hz or the nearest allowed. A rate the resolution refuses gives an error saying which rates it allows. |
| Picture-in-picture | `switch` | Turn picture-in-picture on or off. |
| Picture-in-picture size | `select` | One quarter, one ninth, one sixteenth or one twenty-fifth of the screen, or side by side. |
| Freeze, Video mute, Audio mute | `switch` | Freeze the picture, or mute the video or audio output. |
| Audio: volume (default=100) | `number` | Output volume, 0 to 100. |
| Picture: colour / tint / brightness / contrast / sharpness (each name ends with its default, for example `(default=64)`) | `number` | Picture controls, 0 to 128, **for the selected input**. A control the unit does not offer for the selected input is unavailable. |
| Audio: input gain | `number` | Audio gain of the selected input, -50 to +9 dB. |
| Aspect ratio | `select` | 4:3 or 16:9 for the selected input (each input keeps its own). Configuration category. |
| Signal standard | `sensor` | The video standard the unit detects (None, NTSC 3.58, NTSC 4.43, PAL or SECAM). Diagnostic. |
| User preset: recall 1 ... | `button` | DSC 301 HD only. Recalls a user preset of the selected input. |
| Guarded: save user preset 1 ... | `button` | DSC 301 HD only (configuration category). Saves the selected input's current settings into a user preset. Guarded when the preset is already saved. |
| Refresh user presets | `button` | DSC 301 HD only (configuration category). Reads every input's user presets (it takes about a minute: each is recalled, then everything is put back). |
| User presets | `sensor` | DSC 301 HD only. Diagnostic. Every input's user presets as last read by **Refresh user presets**, and when they were read. |
| Firmware, part number, Connection | `sensor` / `binary_sensor` | Diagnostic. |

The DSC 301 HD also has the following. Most of them belong to the selected input, or to an input you choose:

| Entity | Type | What it does |
| -- | -- | -- |
| Auto switch | `select` | The unit's automatic switching to the input that has a signal. |
| HDMI output format | `select` | The format of the HDMI output. |
| Video switching effect | `select` | The effect used when the input changes. |
| Test pattern | `select` | Shows one of the unit's test patterns. |
| Screen saver mode | `select` | The unit's screen saver mode. |
| Front panel lock | `select` | The unit's front panel lock. |
| HDCP mode | `select` | The unit's HDCP mode. |
| *Input* audio input type | `select` | The type of audio input used with each input. |
| *Input* aspect ratio | `select` | The aspect ratio for each input. |
| *Format* overscan | `select` | Overscan for each input format. |
| Image width / Image height | `number` | Picture size in pixels, for the selected input (0 to 4400). |
| Horizontal position / Vertical position | `number` | Picture position in pixels, for the selected input (-2200 to +2200). |
| Picture: brightness / contrast / detail / colour / tint (default=64) | `number` | Picture controls, 0 to 127, for the selected input. |
| Audio: gain | `number` | Audio gain of the selected input, -18 to +12 dB. |
| Screen saver timeout (default=501) / Menu timeout (default=60) | `number` | Timeouts in seconds. A screen saver timeout of 501 means never. |
| Input lock (AFL) | `switch` | The unit's input lock. |
| HDCP notification | `switch` | The unit's HDCP notification. |
| HDMI input HDCP | `switch` | HDCP for the HDMI input. |
| *Input* film mode / *Input* auto memory | `switch` | Film mode and auto memory for each input. |
| Pixel phase, Total pixels, Horizontal start, Vertical start, Active pixels, Active lines (untested) | `number` | Off by default. Analogue picture geometry. Untested. |
| Auto-Image / Auto-Image and fill / Auto-Image and follow aspect (untested) | `button` | Off by default (configuration category). Runs an Auto-Image on the selected input. Untested. |
| Input format, Horizontal frequency, Vertical frequency | `sensor` | Diagnostic. What the unit detects on the selected input. |
| Temperature | `sensor` | Diagnostic. The unit's temperature in °C. |
| HDCP status (input) / HDCP status (output) | `sensor` | Diagnostic. |
| Input lock status / Screen saver status | `sensor` | Diagnostic. |
| EDID: *Input* | `sensor` | Diagnostic. The EDID of inputs 2 and 3 (read only: the DSC's EDID cannot be changed). |
| *Input* signal | `binary_sensor` | On while the input has a signal. |

<img width="848" alt="Extron-configure-dsc301" src="https://github.com/user-attachments/assets/ca8add09-c7da-48c1-b7ad-9e518c13059d" />

From testing:

* **Picture: colour** is offered on inputs 1 to 4 only. The unit refuses **Picture: tint** while the
  input carries a PAL signal.
* Mutes and freeze are dynamically changed on the device. The video output mutes itself when
  the selected input has no signal and choosing a different input clears audio
  mute and freeze. The integration reads them again after every input change.

<img width="850" alt="Extron-dsc301-controls" src="https://github.com/user-attachments/assets/a3418024-0282-4181-a465-ff9de8df31a1" />

## Limitations

* **Front panel lock:** only limits the physical device's front panel. Commands from Home
  Assistant still work while it is on.
* **I/O groups** only limit which ties the front panel allows; commands from
  Home Assistant ignore them.
* **Preset: recall** restores the preset's ties only.
* **Volume** is shown using the unit's own scale (some use 0 to 64, others 0 to 100).
* **Clock and time zone:** the device's clock shows local time, so it moves when
  the time zone changes. Choosing a **Clock: time zone** therefore also sets the clock
  to Home Assistant's local time. Offsets that are not a whole or half hour
  (such as +05:45) are not offered. This is a limit of the device's firmware, not the integration. A device that has its offset set some other
  way shows no choice selected.
* **Clock: unit time:** the unit gives no time zone with its clock, so the sensor
  reads it as Home Assistant's local time.
* **Cleared presets:** a unit that is told by another controller to clear a
  preset does not always announce it, so the integration finds out at the next
  full refresh (adjustable at **Configure > Settings** and set to 60 seconds by default).
* The password prompt and user-level logins have not been tested on a real unit.

# Extron AV Matrix dashboard card:

Included with this integration is a Home Assistant dashboard card that shows an Extron switcher as a customisable, virtual front panel, with numerous customisations and enhancements.

The card reads the integration's Status sensor and calls the integration's actions.

## What it does (subject to device support).

- Routing: works for input>output/s or output>input.
- **OFF** disconnects a chosen output. A disconnected output shows `--`.
- **VIDEO**, **AUDIO** and **AFV** show and enable independent control of audio and video layers.
- **STO** and **RCL** store and recall presets. On a unit with more presets than input buttons (for example 60 presets and 16 input buttons), the input buttons act as digits, with button "10" as "0". Press two digits for a two-digit preset (**10** then **3** gives preset 3 straight away). If you press a single digit and stop, it is used as it stands after four seconds. A store needs **ENTER** and a filled preset needs **ENTER** to overwrite it. A recall needs no **ENTER**. Where every preset has its own input button, one press chooses it.
- A three-line virtual LCD status window shows what is happening and shows prompts that guide you in use.
- Seven segment displays show which input feeds each output.
- A straight (single-output) switch gets a simpler panel automatically: there is no OUTPUT section, no ALL button and no INPUT heading, and pressing an input routes it at once (`INPUT 05 > OUTPUT`). The lit input button shows the current route.
- **Six optional custom buttons** run any Home Assistant action (a script, a scene or any action call). Each can be set to need **ENTER** first, if wanted. To switch a device, choose **Perform action** and pick the action (for example `light.toggle`) and its target. **Toggle** and **More info** act on an optional **Entity** set for that button.
- **LOCK** locks the virtual panel of the specific display on which it is pressed. This status is held in that browser and survives a reload. This means that a wall panel can be protected from accidental button presses. It does not alter the unit's own front panel lock or other instances of the dashboard card. Hold the button for three seconds to lock or unlock. A normal tap only shows `HOLD FOR 3 SECONDS TO LOCK`, so an accidental touch cannot un/lock the panel. The window then shows `PANEL LOCKED` or `PANEL UNLOCKED`.
- Press and hold any button on a touch screen to see its long name in the status window.
- **Powered off.** When the device is powered off or not reachable by the integration, the card's lights and seven segment displays go dark and the window shows `OFFLINE`. The panel will light back up and show the latest routing once power and/or the connection is restored.

<img width="2058" alt="Extron-panel-config-setup" src="https://github.com/user-attachments/assets/fa15b521-3d6e-4b6f-8930-f5ae4ac7054a" />

## Setting it up

In the card editor, choose the unit's **Status** sensor (for example `sensor.dining_room_status`). Only the Status sensors of your Extron switchers are listed. Everything else is optional. The editor has four tabs:

| Tab | What it does |
| --- | --- |
| Configuration | The unit; buttons per row (2, 4, 8, 16 or 32); display/hide: rack-mount ears, the status window, the seven segment displays (and their colour), the function buttons panel (STO, RCL, LOCK, ALL, OFF and ENTER), the LOCK button (and its hold time), the custom buttons panel, volume, mode functions and the model number row. You can invert the Input and Output rows and change the background colour of the virtual panel; adjust the hold time before a button's long name is shown. For a unit with a single output the seven segment options are not shown. |
| Button styles | Customisable button colours for video, audio and audio follows video statuses, with colour-blind-safe defaults and a "Return to default" button. |
| Custom buttons | Customisable panel heading, then six expandable rows. Each button has a label (up to four characters), a long name, an action, an optional entity (for Toggle and More info), and "Enforce PRESS "ENTER" before running". Every button's row has a "Show" switch (a hidden button is greyed out in the editor and the remaining buttons close up on the card to fill the gap it leaves), handles to change button order and a delete option. |
| Button names | Short (four-character) and long names for video and audio inputs and outputs (the output lists are hidden for a single-output unit). Short labels can be blank. Each list has a paste box (one name per line) and the option to "Use the integration's names". |

Names default to those defined in the integration but can be renamed in each card. A short label for a button whose integration name is still at default (eg "Input 001 Video") is left blank and the button shows only its panel number.

<img width="2060" alt="Extron-panel-config-custom-buttons" src="https://github.com/user-attachments/assets/a28c7590-8ff5-49a1-bdf8-9264b50e450e" />
<img width="2058" alt="Extron-panel-config-button-styles" src="https://github.com/user-attachments/assets/f0032d0a-ac5b-426a-9d8d-021fab417282" />
<img width="2074" alt="Extron-panel-config-button-names" src="https://github.com/user-attachments/assets/d677dac4-1146-4431-bf8d-807cdad5cdfe" />

## Mini card

Set **Card type** to **Mini** for a compact card: one drop-down that sends the chosen input to **every** output (video only, or video and audio together on a unit with an audio side). Type in the drop-down's filter box to narrow the list, for example "1" lists every input with a 1 in its name or number, then choose with the mouse, or with the arrow keys and Enter (Esc closes it). Above it an LCD row shows the input now routed, or **MIXED** when the outputs differ, **NONE**, **OFFLINE**, **SWITCHING...** or **ERROR**. Below it is the card's name.

The Mini card has none of the Full card's buttons, including LOCK and ENTER, and it ignores the Full card's LOCK. For Mini the editor shows a single page: the Status sensor, Card type, LCD row, Card name at the foot (with its text box) and Unit colour. Your Full card settings are kept if you switch back to Full.

| Key | Default | What it does |
| -- | -- | -- |
| `card_type` | `full` | `full` or `mini`. |
| `mini_show_lcd` | `true` | Show the LCD row above the drop-down. |
| `mini_show_name` | `true` | Show the card's name below it. |
| `mini_name` | blank | The name to show. Blank uses the unit's name, then its model. |

```yaml
type: custom:extronav-matrix-panel-card
entity: sensor.dining_room_status
card_type: mini
mini_show_lcd: true
mini_show_name: true
mini_name: Dining room
```

## Messages when the sensor cannot be used

| Message | What it means |
| --- | --- |
| Selected sensor not found. Check that you are using the correct Extron status sensor. | The sensor is missing, or it is `unavailable` with no remembered layout (the integration is not loaded or the unit is off). |
| Selected sensor is incorrect. The Status sensor of an Extron matrix switcher must be selected. | The sensor exists but it is not an Extron matrix switcher's Status sensor. |
| Sensor unavailable. Check that the device and the Extron integration are online. | The unit is off or not reachable, and the card is showing its remembered layout. |

## Limits

- The card supports single and matrix switchers but not other device types supported by the integration.
- The card does not show the unit's own front panel lock state, it shows a specific dashboard panel's lock state.
- For custom buttons that call an action (`perform-action`), the card reports success or failure. Other action types (navigate, URL, more info, toggle) are handed to Home Assistant, which does not report back, so they always show as done.

## Accessibility

- Every button can be reached with Tab and pressed with Enter or Space, and the focused button has a clear outline. To lock or unlock from the keyboard, hold Enter or Space on LOCK for the lock hold time.
- Each button announces its long name and state, for example "Output 3, Kitchen, selected". The status window is announced when its message changes.
- Nothing depends on colour alone, and all colours can be changed.
- With reduced motion requested, flashing becomes a steady light and scrolling stops. Nothing flashes more than three times a second.

## Possible future enhancements

- Expand card compatibility to include layouts for presentation scalers, digital video processors and signal generators.

## Licence

The code was written with Claude.

This integration was not written by, or with the endorsement or support of, Extron but meets the need to extend the life of devices that are no longer supported by the manufacturer and might otherwise go to landfill.

MIT (see the `LICENSE` file). Copyright (c) 2026 Joel Goodman.
