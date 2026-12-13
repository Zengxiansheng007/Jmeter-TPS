"""Build JMeter plan elements and properties."""

import xml.etree.ElementTree as ET


def element(tag, gui, title):
    return ET.Element(tag, guiclass=gui, testclass=tag, testname=title, enabled="true")


def setprop(node, key, value, kind="stringProp"):
    prop = node.find(f"./*[@name='{key}']")
    if prop is None:
        prop = ET.SubElement(node, kind, name=key)
    prop.tag = kind
    prop.text = value
