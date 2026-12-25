from setuptools import setup

setup(
    name="as2_localization", version="0.1.0", packages=["as2_localization", "shared"],
    package_dir={"shared": "../../../shared"},
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/as2_localization"]),
        ("share/as2_localization", ["package.xml"]),
    ],
    install_requires=["setuptools", "numpy"],
)
