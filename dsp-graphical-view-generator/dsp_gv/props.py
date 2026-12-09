"""Tables: IR field <-> uiModel property (shared by parser and emitter)."""
from __future__ import annotations

import re
import uuid

CLS = "sap.cdw.querybuilder."
CM = "sap.cdw.commonmodel."
UI = "sap.cdw.querybuilder.ui."
FONT = 'bold 11px "72","72full",Arial,Helvetica,sans-serif'

# Column: (IR attribute, uiModel property)
COLUMN_PROPS = [
    ("name", "name"), ("new_name", "newName"), ("label", "label"), ("dtype", "dataType"),
    ("length", "length"), ("precision", "precision"), ("scale", "scale"),
    ("index_order", "indexOrder"), ("key", "isKey"), ("not_null", "isNotNull"),
    ("dimension", "isDimension"), ("measure", "isMeasure"), ("aggregation", "defaultAggregation"),
    ("aggregated", "isAggregated"), ("calculated", "isCalculated"), ("expression", "expression"),
    ("removed", "isRemoved"), ("visible", "isVisible"), ("semantic", "semanticType"),
    ("foreign_key", "foreignKey"), ("foreign_text", "foreignText"),
    ("foreign_hierarchy", "foreignHierarchy"), ("native_type", "nativeDataType"),
    ("allowed_expressions", "allowedExpressions"), ("filter_enabled", "filterEnabled"),
    ("simple_calculation", "simpleCalculation"),
]
AI_KEYS = ("isMeasureBeforeAI", "isMeasureAI", "isNotNullBeforeAI", "isKeyBeforeAI", "isKeyAI")
COLUMN_REF_PROPS = ("labelElement", "unitTypeElement", "latitudeElement", "longitudeElement")
COLUMN_HANDLED = {p for _, p in COLUMN_PROPS} | set(AI_KEYS) | set(COLUMN_REF_PROPS) | {"classDefinition", "successorElement"}

# Entity/DimensionNode properties that are typed in SourceInfo
SRC_PROPS = [
    ("label", "label"), ("type_code", "type"), ("category", "dataCategory"),
    ("modification_date", "modificationDate"), ("deployment_date", "deploymentDate"),
    ("object_status", "#objectStatus"),
]
SRC_REFS = {"context", "representativeKey", "compoundKeySequence", "hierarchies", "parameters", "elements", "successorNode", "name", "classDefinition"}
SRC_HANDLED = {p for _, p in SRC_PROPS} | SRC_REFS

OUT_PROPS = [("category", "dataCategory"), ("modification_date", "modificationDate"),
             ("deployment_date", "deploymentDate"), ("object_status", "#objectStatus")]
OUT_REFS = {"elements", "associations", "hierarchies", "parameters", "compoundKeySequence", "representativeKey",
            "hierarchyNameColumn", "viewDataAccessControls", "hierarchyWithDirectory", "name", "classDefinition"}
OUT_HANDLED = {p for _, p in OUT_PROPS} | OUT_REFS

MODEL_PROPS = [("modification_date", "modificationDate"), ("deployment_date", "deploymentDate"), ("object_status", "#objectStatus")]
MODEL_HANDLED = {p for _, p in MODEL_PROPS} | {"classDefinition", "name", "label", "output", "nodes", "diagrams", "associations", "contexts", "types"}

NS = uuid.UUID("c3c1d3d6-5f0b-4f43-9f7e-d59d9d5b7a11")


def uid(*parts) -> str:
    """Deterministic UUIDv5 from arbitrary parts."""
    return str(uuid.uuid5(NS, "|".join(str(p) for p in parts)))


_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def is_uuid(s) -> bool:
    return isinstance(s, str) and bool(_UUID_RE.match(s))
