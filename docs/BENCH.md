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

This tests the real board and firmware with messages. It does not feed simulated sensor signals into the board's sensor pins.
