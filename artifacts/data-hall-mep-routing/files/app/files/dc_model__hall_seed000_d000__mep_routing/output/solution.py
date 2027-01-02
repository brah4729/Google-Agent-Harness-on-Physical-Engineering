import ifcopenshell
from ifcopenshell.api import run
import sys

def create_model(filename):
    model = ifcopenshell.file()
    # Simple project creation
    project = run("root.create_entity", model, ifc_class="IfcProject", name="Hall")
    # ...
    with open(filename, "wb") as f:
        f.write(model.to_string().encode())

if __name__ == "__main__":
    create_model(sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc")
