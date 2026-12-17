# Liquibase catalog per layer / schema

By default every Liquibase changelog of a repo connects to ONE catalog per environment, `catalogName` in `cicd/pipelines/liquibase_db_config.json`.
Liquibase keeps its tracking tables (`databasechangelog`, `databasechangeloglock`) in the connection's default catalog, in a schema named after the changelog folder
(`src/sql/<layer>/release/<major.minor>/<schema>/changelog.xml`, so `<schema>`).

That is a problem when a repo deploys objects to a catalog other than the default one, for example a gold schema in `<domain>_gold_<env>` while the connection is
`<domain>_silver_<env>`: Liquibase looks for `<domain>_silver_<env>.<schema>` and fails with a schema-not-found error unless an empty schema of that name is created
only to hold the tracking tables.

## Configuration

`catalogName` stays the default. An optional `layerCatalogs` map overrides it for a layer or for one schema of a layer:

```json
{
  "dev": {
    "dbUrl": "...",
    "warehousesId": "...",
    "spID": "...",
    "catalogName": "legal_silver_dev",
    "layerCatalogs": {
      "gold": "legal_gold_dev",
      "silver/special": "legal_silver_alt_dev"
    }
  }
}
```

For each changelog the catalog is the first that exists of:

1. `layerCatalogs["<layer>/<schema>"]`
2. `layerCatalogs["<layer>"]`
3. `catalogName`

| Changelog (layer / schema) | Catalog used |
|---|---|
| `silver` / `conformed` | `legal_silver_dev` (`catalogName`) |
| `silver` / `special` | `legal_silver_alt_dev` |
| `gold` / `clm` | `legal_gold_dev` |

A repo that has no `layerCatalogs` key behaves exactly as before. If none of the three exists, the job stops with `no Liquibase catalog for layer ... schema ...`.

## What it changes

- `databricks-build-pipeline.yml` and `databricks-deploy-pipeline.yml` (both Liquibase blocks of the deploy workflow): the `%%%catalog%%%` placeholder of
  `cicd/pipelines/liquibase_template.properties` is filled per changelog, in the loop that already writes one `.properties` file per changelog.
- `ConnCatalog` therefore becomes the layer's catalog, and the tracking tables are created in `<catalog>.<schema>` of that catalog.
- SQL scripts still name their objects with full names (`catalog_${environment}.schema.object`), so where the objects are created does not change.

## Things to know

- The tracking tables of a changelog now live in the catalog that is chosen for it. A repo that moves an existing layer to another catalog starts with an empty
  tracking table there, so every changeset of that layer would run again. Use this for new layers; for an existing layer, move or recreate the tracking tables first.
- The service principal needs `CREATE TABLE` (and `USE SCHEMA`) on `<catalog>.<schema>` for the tracking tables.
- `%%%environment%%%` and the other placeholders are unchanged.

## The `txn` layer

`txn` is a layer next to `bronze`, `silver`, `gold` and `platinum`: the changelog action, `generate_changelog.py` and the build and deploy workflows all accept it
(`src/sql/txn/<schema>/<major.minor>/ddl|dml|dql|dcl/deploy|rollback/<number>_<name>.sql`, changelog generated at `src/sql/txn/release/<major.minor>/<schema>/changelog.xml`).
Layers are deployed in this order: `bronze`, `txn`, `silver`, `gold`, `platinum`. The folder level `<schema>` is required, so `src/sql/txn/1.0/ddl/...` (no schema folder) is
ignored; use `src/sql/txn/<schema>/1.0/ddl/...`. A `txn` catalog can be set with `layerCatalogs["txn"]` like any other layer. The `liquibase_rollback_layer` input accepts `txn`.
