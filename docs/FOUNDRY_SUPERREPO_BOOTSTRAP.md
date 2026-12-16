# DragData — SuperRepo / Ontology-as-code bootstrap

**Status:** implementation sequence and relationship-definition pattern. No Foundry tenant or SuperRepo has been created. The current JSON manifest is still the DragData-side contract, not a Foundry Ontology-as-code package.

## 1. Why a tenant-backed import comes first

DragData's 17 object types are backed by generated synthetic CSV datasets. The target Foundry Project must first contain the uploaded raw and cleaned datasets, then Ontology Manager must bind the actual dataset resources to object types and properties. The object types must then be imported into the SuperRepo so the generated imports refer to the actual tenant Ontology resources.

Do not create an empty Ontology-as-code object type for a dataset-backed object and assume that it will automatically bind to the DragData CSV. Palantir documents two workflows: create a dataset-backed object type in Ontology Manager, or use a SuperRepo for code-first definitions. For this project the dataset-backed import path is the safer initial pilot because the object resources and property mappings are bound to tenant-created datasets.

## 2. Tenant bootstrap sequence

1. Obtain owner approval and a named synthetic-only Foundry enrollment. No purchase or paid resource is authorised by this document.
2. Create a Project with the `SYNTHETIC_ONLY` marking. Give the implementer Project Editor and Ontology Manager access, plus Workshop and Developer Console access only when those stages begin.
3. Upload the 17 root object datasets and build/validate the clean typed datasets using `FOUNDRY_DEPLOYMENT_ACCEPTANCE.md`. Upload the relationship plan and projections as supporting contract artifacts; they are not separate tax-domain object types.
4. In Ontology Manager, create the 17 dataset-backed object types with primary key `version_id` and title key `label`; map properties to the clean dataset columns and verify all type declarations against `src/dragdata/foundry/ontology.json`.
5. Create `DependencyBinding` as an internal relationship-backing type using `objects_DependencyBinding`. It is not a new tax-domain concept.
6. Configure the 24 type-specific foreign-key properties on `DependencyBinding`. For each binding row, only the exact source-type and target-type FK fields should be populated; the other typed FK fields remain blank.
7. Create the required many-to-one endpoint-to-`DependencyBinding` side links listed in `foundry/datasets/native_ontology_plan.json`.
8. Create each of the 34 object-backed relationship link types using its corresponding source-side and target-side intermediary links. Validate the backing-object metadata is visible in the selected Foundry experiences.
9. Once the types exist in Ontology Manager, use the import command displayed by Foundry (the documented workflow is `foundry import ontology`) to codify those existing types in the SuperRepo.
10. Create the SuperRepo component structure with an `ONTOLOGY` component under `./ontology`. Add TypeScript functions and an APP component only after their own dependencies and permission contracts are ready.
11. Use the imported Ontology definitions as references in `ontology/src/ontology.mts`; author code-first additions and link definitions there. Do not commit tenant-specific generated imports, RIDs or secrets into the vendor-neutral core.
12. Run SuperRepo preview and compile checks, deploy only to the approved development enrollment, generate an OSDK for the selected Ontology resource subset and execute the acceptance suite.

## 3. Object-backed relationship pattern

The TypeScript OSDK Maker documentation demonstrates an intermediary-object pattern:
- define the intermediary object type;
- define a many-to-one link from the first endpoint type to the intermediary object using its typed FK property;
- define a many-to-one link from the second endpoint type to the intermediary object using its typed FK property;
- define the object-backed relationship using both `linkToIntermediary` references and the intermediary object type.

DragData's plan expresses this pattern for all 34 concrete endpoint pairs. For each pair, read these fields from `native_ontology_plan.json`:
- `apiName`: object-backed link API name;
- `sourceObjectType` / `targetObjectType`: exact endpoint types;
- `sourceForeignKey` / `targetForeignKey`: the typed properties on `DependencyBinding`;
- `sourceSideLinkApiName` / `targetSideLinkApiName`: many-to-one side-link API names;
- `backingDataset`: the single `objects_DependencyBinding` root dataset;
- `projectionDataset`: a pair-specific validation projection, not a distinct ontology backing object.

Do not create 34 separate intermediary object types or 34 separate backing-object datasources. The intended design uses one `DependencyBinding` object type and dataset, with 34 pair-specific projections retained for local validation and reconciliation.

## 4. SuperRepo component structure

Palantir's SuperRepo tutorial documents a root `foundry.yml` file that lists components. The initial ontology-only component can follow this shape:

```yaml
components:
  - type: ONTOLOGY
    path: ./ontology
```

When the application and TypeScript functions are actually ready, their component entries can be added using the documented component types. Do not add placeholder app/function components merely to make the repository appear deployed.

## 5. Required compile and tenant checks

- All 17 imported object types resolve to the intended datasets and property mappings.
- The object-type and property API names are stable and match the local contract.
- The 24 typed FK properties are mapped to their respective columns.
- All 16 source-side and 8 target-side many-to-one side links exist with correct cardinalities.
- All 34 object-backed link definitions reference the correct intermediary side links and `DependencyBinding`.
- The SuperRepo generated OSDK compiles; no generated output is hand-edited.
- Preview behavior matches the synthetic local reference graph for the agreed fixtures.
- A tenant deployment and tenant-level acceptance are recorded before claiming Foundry native compatibility.

## Official Palantir references

- [SuperRepo tutorial](https://www.palantir.com/docs/foundry/superrepo/tutorial-develop-with-a-superrepo)
- [SuperRepo core concepts](https://www.palantir.com/docs/foundry/superrepo/core-concepts)
- [OSDK Maker package](https://github.com/palantir/osdk-ts/tree/main/packages/maker)
- [Create object type](https://www.palantir.com/docs/foundry/object-link-types/create-object-type)
- [Create link type and intermediary-object links](https://www.palantir.com/docs/foundry/object-link-types/create-link-type)

A local TypeScript preview is not a substitute for deployment and validation on the actual target enrollment.
