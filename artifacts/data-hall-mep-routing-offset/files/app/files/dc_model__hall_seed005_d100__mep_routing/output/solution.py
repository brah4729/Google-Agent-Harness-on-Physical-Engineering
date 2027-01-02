
import ifcopenshell
import ifcopenshell.api
import sys

def create_ifc_file():
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Data Hall")
    
    length_unit = ifcopenshell.api.run("unit.add_si_unit", model, unit_type="LENGTHUNIT", prefix="MILLI")
    angle_unit = ifcopenshell.api.run("unit.add_si_unit", model, unit_type="PLANEANGLEUNIT")
    
    ifcopenshell.api.run("unit.assign_unit", model, units=[length_unit, angle_unit])
    
    # Spatial Structure
    site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="Site")
    building = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name="Building")
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="Data Hall Storey")
    
    # Correct signature: (file, products: list, relating_object)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[site], relating_object=project)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[building], relating_object=site)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=building)
    
    return model

if __name__ == "__main__":
    model = create_ifc_file()
    filename = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
    model.write(filename)
    print(f"Model written to {filename}")
