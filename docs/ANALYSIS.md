# Analysis

## Quick sums

The **Analysis** page has four: arm strength, arm vibration, heat and wind. They use textbook formulas. Each result lists what it leaves out. Replace the material values in `config/materials.json` with your supplier's data. For a carbon tube, use your own test pieces.

Keep a result as a record, then have a person review it. A positive margin here does not replace a full simulation or a test.

## Ansys

You need a licensed Ansys Mechanical APDL and Python 3.12 or later.

```bash
uv tool install ansys-mapdl-mcp==0.3.2
```

Turn on **Structural analysis** on the **Add a tool** page. More tools appear once it has started or joined MAPDL. Running Python code through it is a critical call, because that code can do anything on your computer.

## OpenFOAM

OpenFOAM runs in Linux, so on Windows it needs WSL2 with Ubuntu. Install OpenFOAM there as [its site](https://openfoam.org/download/) describes. Then, inside Ubuntu:

```bash
git clone https://github.com/0xFFD/openfoam-mcp ~/openfoam-mcp && cd ~/openfoam-mcp && git checkout f7bef83bc7d95739c2884d344059dce97a412361
```

```bash
python3 -m venv .venv && .venv/bin/pip install . && mkdir -p ~/aerora-cfd
```

Turn on **Airflow** on the **Add a tool** page. If your Linux has another name than `Ubuntu`, change it in the arguments there.

A CFD case can contain code, so a run is not isolated from the files in your Linux. Only run cases that you or Claude made. Compare one simple case with a known result before you trust the numbers.
