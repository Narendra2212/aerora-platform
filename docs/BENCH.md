# Test bench

Take the propellers off before you flash or test a board. Disconnect the motor power too, unless a test needs it. Aerora asks for both, but it cannot see them.

## Bench data

Import a CSV on the **Test bench** page. The first row holds the column names.

| Test | Needed columns | Also used |
|---|---|---|
| Motor | throttle, thrust, voltage, current | torque, rpm, temperature, vibration |
| Battery | time, voltage, current | temperature |
| ESC | time, voltage, current, temperature | output_w |

Names such as `thrust_n`, `Thrust (kgf)` or `Voltage (V)` are understood. All of them are in `src/aerora/bench.py`. Hold each throttle step for a few seconds, so that its mean is steady.

Set your limits in `config/bench.json`. A limit of `null` is not checked. A value outside its limit opens an issue.

A motor result can replace the estimate in **System design**: put its evidence ID in the field "Motor test". A battery result updates the battery's capacity and resistance.

## Connect a probe

Install Rust, then the reviewed version of the debugger server:

```bash
cargo install --locked --git https://github.com/Adancurusul/embedded-debugger-mcp --rev b6d4d8b3c35178104c2e45a7a180cca1f8adf81a
```

Turn on **Board debugger** on the **Add a tool** page. If it is not found, enter the full path of `embedded-debugger-mcp.exe` there. Then choose **Find probes** under **Tool connections** and note the probe's serial number.

Check the processor names in `config/flash_targets.json` against the markings on your boards. The ESC's name comes from a schematic symbol of a development board and must be confirmed.

## Flash a board

1. Add the `.elf` or `.hex` file on the page. Its checksum is recorded.
2. Choose the board, image and probe, and confirm the two safety points.
3. Approve the call. Type `flash_board` to confirm.

Aerora checks the image again, writes it, reads it back, restarts the board and records the result. If the read-back fails, treat the board as unusable until it has been flashed again. A board in a released aircraft is refused.

The purpose **Signed release** accepts only an image from a release that was signed under **Software security**.

## Hardware-in-the-loop

Scenarios are in `config/hil.json`. Each one sends inputs, listens to MAVLink messages and checks them.

```json
{
  "name": "Battery low warning",
  "about": "The controller reports a low battery when the supply is turned down",
  "duration_s": 20,
  "inputs": [{"at_s": 2, "message": "COMMAND_LONG", "fields": {"command": 512, "confirmation": 0, "param1": 1, "param2": 0, "param3": 0, "param4": 0, "param5": 0, "param6": 0, "param7": 0}}],
  "checks": [{"message": "SYS_STATUS", "field": "voltage_battery", "after_s": 5, "min": 38000, "max": 40000}]
}
```

- A check needs `min`, `max` or `min_rate_hz`. `after_s` and `until_s` set its time window. The numbers above are only an example.
- A scenario that can arm or move something must also say `"motor_power_off": true`.
- An armed controller is refused. Parameters cannot be changed from a scenario.
- The connection is a serial port such as `COM5`, or an address such as `udpin:0.0.0.0:14550`. Close the ground station first, because only one program can use the port.

## Simulated flights

Here the real board flies a simulated aircraft. Aerora calculates the flight and sends the board its sensor values. The board's motor commands move the model. This shows what the real firmware does when the barometer fails, GPS is lost or a motor stops, without anything in the air.

**What your firmware needs.** A simulation mode that you add to the Simulink model:

| The firmware must | MAVLink message |
|---|---|
| Report the mode. Aerora sends nothing to a board that does not. | `HEARTBEAT` with the flag `MAV_MODE_FLAG_HIL_ENABLED` (32) in `base_mode` |
| Use these values in place of its own sensors | `HIL_SENSOR` and `HIL_GPS` |
| Send its motor commands, 0 to 1, at least twice a second. Best is after every sensor message. | `HIL_ACTUATOR_CONTROLS` |
| Keep the real motor outputs off | None |
| Disarm on command 400 with 0 | `COMMAND_LONG` |

These are the messages that PX4's own simulation mode uses.

**Set up once, in `config/hil.json`:**

1. `inertia_kg_m2`: roll, pitch and yaw inertia from Fusion's mass properties, for the flight mass.
2. `yaw_torque_per_thrust_m`: motor torque divided by thrust, from a motor bench test.
3. `motors`: check the order, place and direction (seen from above) against your firmware, then set `motors_confirmed` to `true`.
4. `take_off`: the messages that arm your firmware and start the flight, such as `COMMAND_LONG` 400 and 22.
5. The limits of each flight. They are empty, because only you can say how much height loss or drift is acceptable.

**Run one flight:**

1. Remove the propellers and disconnect the motor power.
2. Restart the board, so that it starts from fresh estimates.
3. Choose the flight on the **Test bench** page and approve the run.

Checks can use what really happens to the model: message `SIM` with `altitude_m`, `distance_m`, `speed_m_s`, `climb_m_s`, `tilt_deg` and more. `SIM_ATTITUDE_ERROR` (`degrees`) and `SIM_HEIGHT_ERROR` (`metres`) compare the board's own estimate with the truth. A crash, or no take-off, always fails. The flight path is kept as a CSV file.

The link needs about 160,000 baud for 200 sensor messages a second, so use USB or 921600 baud. The start point sets the magnetic field; change `home` to your test site.

**What it does not show.** The model has no propeller wash, ground effect, flexible arms, moving paint, battery sag or tether. The real sensors and their wiring are not used. A pass here comes before a careful first flight, not instead of one.
