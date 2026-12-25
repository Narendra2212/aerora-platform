def build_review_prompt(pcb_data):
    return f"""
Analyze the following KiCad PCB data.

This is a flight-controller PCB developed by Aerora Dynamics.

PCB DATA
========

{pcb_data}

Perform the complete PCB review according to your system
instructions.

Pay particular attention to actual connectivity and relationships
between components and nets.

Do not assume information that is not present.

Return ONLY the required JSON.
"""