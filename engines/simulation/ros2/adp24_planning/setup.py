from setuptools import setup

setup(
    name="adp24_planning",
    version="0.2.0",
    packages=["adp24_planning"],
    data_files=[("share/ament_index/resource_index/packages", ["resource/adp24_planning"]),
                ("share/adp24_planning", ["package.xml"]),
                ("share/adp24_planning/launch", ["launch/adp24_mission.launch.py"])],
    install_requires=["setuptools"],
    zip_safe=True,
    description="AD-P24 planning nodes (simulation only)",
    license="Proprietary",
    entry_points={"console_scripts": ["mission_node = adp24_planning.mission_node:main"]},
)
