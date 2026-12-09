"""Intermediate representation (IR) of a graphical DSP view.

The IR is deliberately *typed and low-loss*: known properties are
fields (``None`` = property missing in the uiModel), everything else lives in ``extra``
(raw values). References between objects are not kept as UUIDs but as
name or index:

* Column references within a node: ``Column.refs[<Property>] = <new_name>``
* Successor element: ``Column.succ`` = index of the column in the successor node
  (Join: index into the join elements; Union: index into the union elements)
* Node references: node name (``Node.inputs``)
* Join mapping: ``(index in left input, index in right input)``

Deterministic IDs are only created in the emitter (uuid5).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# --- Node kinds -----------------------------------------------------------
ENTITY = "entity"
PROJECTION = "projection"
FILTER = "filter"
CALC = "calc"
AGGREGATION = "aggregation"
JOIN = "join"
UNION = "union"
OUTPUT = "output"

# uiModel classes <-> node kind
CLASS_OF_KIND = {
    ENTITY: "Entity", PROJECTION: "RenameElements", FILTER: "Filter",
    CALC: "CalculatedElements", AGGREGATION: "AggregatedElements",
    JOIN: "Join", UNION: "Union", OUTPUT: "Output",
}
KIND_OF_CLASS = {v: k for k, v in CLASS_OF_KIND.items()}
SYMBOL_OF_KIND = {
    ENTITY: "EntitySymbol", PROJECTION: "RenameSymbol", FILTER: "FilterSymbol",
    CALC: "CalculatedSymbol", AGGREGATION: "AggregationSymbol",
    JOIN: "JoinSymbol", UNION: "UnionSymbol", OUTPUT: "OutputSymbol",
}

# Semantic Usage
USAGES = ("relational", "dimension", "fact", "fact_legacy", "text", "hierarchy", "hierarchy_dir")


@dataclass(kw_only=True)
class Column:
    """Column (uiModel element) of a node."""
    name: str                       # ``name`` = original name (kept on rename)
    new_name: str                   # ``newName`` = current name
    label: str = ""
    dtype: Optional[str] = None     # ``dataType``; None = cds.String (property missing)
    length: Optional[int] = 0
    precision: Optional[int] = 0
    scale: Optional[int] = 0
    index_order: Optional[int] = None
    key: Optional[bool] = None
    not_null: Optional[bool] = None
    dimension: Optional[bool] = None
    measure: Optional[bool] = None
    aggregation: Optional[str] = None      # defaultAggregation
    aggregated: Optional[bool] = None      # isAggregated (AggregatedElements only)
    calculated: Optional[bool] = None
    expression: Optional[str] = None
    removed: Optional[bool] = None         # isRemoved (projection only)
    visible: Optional[bool] = None
    semantic: Optional[str] = None         # semanticType
    foreign_key: Optional[str] = None
    foreign_text: Optional[str] = None
    foreign_hierarchy: Optional[str] = None
    native_type: Optional[str] = None
    allowed_expressions: Optional[list] = None
    filter_enabled: Optional[bool] = None
    simple_calculation: Optional[bool] = None
    ai: dict = field(default_factory=lambda: {
        "isMeasureBeforeAI": False, "isMeasureAI": False, "isNotNullBeforeAI": False,
        "isKeyBeforeAI": False, "isKeyAI": False})
    refs: dict = field(default_factory=dict)   # labelElement/unitTypeElement/latitudeElement/longitudeElement -> new_name
    succ: Optional[int] = None
    plain: bool = False                     # no newName property (commonmodel.Element of the DAC)
    class_def: Optional[str] = None         # None = sap.cdw.querybuilder.Element; otherwise e.g. commonmodel.Element
    extra: dict = field(default_factory=dict)

    @property
    def type(self) -> str:
        return self.dtype or "cds.String"

    @property
    def label_element(self) -> Optional[str]:
        return self.refs.get("labelElement")

    def clone(self, **kw) -> "Column":
        import copy
        c = copy.deepcopy(self)
        for k, v in kw.items():
            setattr(c, k, v)
        return c


@dataclass(kw_only=True)
class Symbol:
    x: float
    y: float
    props: dict = field(default_factory=dict)   # width/height/font/name/displayName/...


@dataclass(kw_only=True)
class Arrow:
    """Arrow (AssociationSymbol) into a node; one arrow per input."""
    points: str
    has_object: bool = False                 # Join: ``object`` = join node
    is_left_input: Optional[bool] = None     # Join: right input carries isLeftInput:false
    props: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class Hierarchy:
    kind: str                       # "parent_child" | "level"
    name: str
    label: str = ""
    parent: Optional[str] = None    # column name (parent_child)
    child: Optional[str] = None
    levels: list = field(default_factory=list)   # column names in level order (level)
    extra: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class EntityParam:
    """commonmodel.Parameter: input parameter of a source."""
    name: str
    label: str = ""
    dtype: Optional[str] = None
    length: Optional[int] = 0
    precision: Optional[int] = 0
    scale: Optional[int] = 0
    target: Optional[str] = None    # name of the ViewParameter
    extra: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class ViewParameter:
    name: str
    label: Optional[str] = None
    dtype: Optional[str] = None
    length: int = 0
    precision: int = 0
    scale: int = 0
    default: Optional[str] = None           # ``default``
    default_value: Optional[str] = None     # ``defaultValue``
    value: Optional[str] = None             # ``value``
    value_help: Optional[dict] = None       # ReferenceEntity properties {entityName, elementName}
    source: Optional[tuple] = None          # (entity node name, parameter name)
    extra: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class Context:
    name: str
    label: str = ""
    space: str = ""
    schema: str = ""
    extra: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class SimpleType:
    name: str
    label: str = ""
    length: int = 0
    precision: int = 0
    scale: int = 0
    extra: dict = field(default_factory=dict)


# --- Nodes -----------------------------------------------------------------
@dataclass(kw_only=True)
class Node:
    kind: str = ""
    name: str
    columns: list = field(default_factory=list)       # list[Column]
    inputs: list = field(default_factory=list)        # names of the input nodes
    orig_name: Optional[str] = None                   # original name, if name was made unique due to a duplicate
    symbol: Optional[Symbol] = None
    arrows: list = field(default_factory=list)        # list[Arrow] parallel to inputs
    extra: dict = field(default_factory=dict)

    def col(self, name: str) -> Column:
        for c in self.columns:
            if c.new_name == name:
                return c
        raise KeyError(f"{self.name}: column {name!r} unknown (present: {[c.new_name for c in self.columns][:12]}...)")

    def index(self, name: str) -> int:
        for i, c in enumerate(self.columns):
            if c.new_name == name:
                return i
        raise KeyError(f"{self.name}: column {name!r} unknown")


@dataclass(kw_only=True)
class SourceInfo:
    """Shared properties of Entity and DimensionNode (source metadata)."""
    label: str = ""
    type_code: Optional[Any] = None        # Entity.type (int) or DimensionNode.type (str)
    category: Optional[str] = None         # dataCategory of the source
    modification_date: Optional[int] = 0
    deployment_date: Optional[int] = 0
    object_status: Any = "1"
    context: Optional[str] = None          # Context name
    representative_key: Optional[str] = None
    compound_key: list = field(default_factory=list)   # column names
    hierarchies: list = field(default_factory=list)    # list[Hierarchy]
    props: dict = field(default_factory=dict)          # alias, isAllowConsumption, remote, localSchema, delta, ...


@dataclass(kw_only=True)
class EntityNode(Node):
    kind: str = ENTITY
    src: SourceInfo = field(default_factory=SourceInfo)
    params: list = field(default_factory=list)          # list[EntityParam]


@dataclass(kw_only=True)
class ProjectionNode(Node):
    kind: str = PROJECTION


@dataclass(kw_only=True)
class FilterNode(Node):
    kind: str = FILTER
    condition: str = ""


@dataclass(kw_only=True)
class CalcNode(Node):
    kind: str = CALC


@dataclass(kw_only=True)
class AggregationNode(Node):
    kind: str = AGGREGATION
    condition: str = ""                      # HAVING: DSP rejects it (invalid SQL), V022; the spec turns it into a filter after the aggregation


@dataclass(kw_only=True)
class JoinNode(Node):
    kind: str = JOIN
    join_type: Optional[str] = None          # None = inner; "left"; right/full/cross UNTESTED
    mappings: list = field(default_factory=list)   # [(index left, index right)]; None sides possible
    left_cardinality: Optional[str] = None
    right_cardinality: Optional[str] = None


@dataclass(kw_only=True)
class UnionNode(Node):
    kind: str = UNION
    union_all: bool = True                   # False (distinct) UNTESTED


@dataclass(kw_only=True)
class OutputNode(Node):
    kind: str = OUTPUT
    category: Optional[str] = None           # dataCategory (DIMENSION/TEXT/SQLFACT/FACT/HIERARCHY/HIERARCHY_WITH_DIRECTORY/None)
    modification_date: Optional[int] = 0
    deployment_date: Optional[int] = 0
    object_status: Any = "0"
    compound_key: list = field(default_factory=list)
    representative_key: Optional[str] = None
    hierarchy_name_column: Optional[str] = None
    hierarchies: list = field(default_factory=list)            # list[Hierarchy] (parent_child)
    hierarchy_with_directory: Optional[list] = None            # raw list (see spec 3.14)
    parameters: list = field(default_factory=list)             # list[ViewParameter]
    props: dict = field(default_factory=dict)                  # isAllowConsumption, isDeltaOutboundOn, ...


@dataclass(kw_only=True)
class DimensionNode:
    """Target of an association (not a pipeline node, not a symbol)."""
    name: str
    listed: bool = True                    # listed in Model.nodes
    columns: list = field(default_factory=list)
    src: SourceInfo = field(default_factory=SourceInfo)
    extra: dict = field(default_factory=dict)

    def index(self, name: str) -> int:
        for i, c in enumerate(self.columns):
            if c.new_name == name:
                return i
        raise KeyError(f"{self.name}: column {name!r} unknown")


@dataclass(kw_only=True)
class Association:
    name: str
    label: str = ""
    target: str = ""                         # name of the DimensionNode (or Entity/DAC)
    target_kind: str = "dim"                 # "dim" | "node" | "dac"
    mappings: list = field(default_factory=list)   # [(output column index|None, target column index|None)]
    at_output: bool = True                         # listed in Output.associations
    in_model: bool = True                          # listed in Model.associations
    extra: dict = field(default_factory=dict)      # initiatedFrom, ...


@dataclass(kw_only=True)
class DacNode:
    name: str
    listed: bool = True
    label: str = ""
    columns: list = field(default_factory=list)
    props: dict = field(default_factory=dict)      # sourceEntityName, principalElementName, ...


@dataclass(kw_only=True)
class ViewDac:
    name: str
    label: Optional[str] = None
    dac: str = ""
    mappings: list = field(default_factory=list)   # [(output column index, DAC column index)]
    at_assoc_output: bool = False                  # DSP additionally lists the ViewDAC in Output.associations
    at_assoc_model: bool = False                   # ... and in Model.associations
    extra: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class ModelInfo:
    modification_date: Optional[int] = 0
    deployment_date: Optional[int] = 0
    object_status: Any = "0"
    extra: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class View:
    name: str
    label: str = ""
    usage: str = "relational"
    nodes: list = field(default_factory=list)         # pipeline nodes; Output last
    dim_nodes: list = field(default_factory=list)
    associations: list = field(default_factory=list)
    dacs: list = field(default_factory=list)
    view_dacs: list = field(default_factory=list)
    contexts: list = field(default_factory=list)
    types: list = field(default_factory=list)
    model: ModelInfo = field(default_factory=ModelInfo)
    editor: dict = field(default_factory=lambda: {"lastModifier": "GRAPHICALVIEWBUILDER", "default": "GRAPHICALVIEWBUILDER"})
    extra_symbols: list = field(default_factory=list)  # raw objects without node reference (join ghost symbols)
    # --- Definition (CSN) ---
    external: Optional[bool] = False                   # @DataWarehouse.consumption.external
    comment: Optional[str] = None
    tags: Optional[list] = None
    dac_usage: Optional[list] = None
    def_extra: dict = field(default_factory=dict)      # non-derived annotations of the definition
    elem_extra: dict = field(default_factory=dict)     # output column -> non-derived CSN element keys
    def_suppress: list = field(default_factory=list)   # derived definition keys the export does not have
    elem_suppress: dict = field(default_factory=dict)  # output column -> derived keys the export does not have (None = whole element)
    query: Optional[dict] = None                       # raw query (parser) or generated (query.py)
    meta: Optional[dict] = None
    pattern: Optional[str] = None                      # override modelingPattern (otherwise from usage)
    capabilities: Optional[list] = None
    warnings: list = field(default_factory=list)

    # --- Access ---
    @property
    def output(self) -> OutputNode:
        for n in self.nodes:
            if n.kind == OUTPUT:
                return n
        raise ValueError(f"View {self.name}: no output node")

    def node(self, name: str) -> Node:
        for n in self.nodes:
            if n.name == name:
                return n
        raise KeyError(f"View {self.name}: node {name!r} unknown (present: {[n.name for n in self.nodes]})")

    def successor(self, node: Node) -> Optional[Node]:
        for n in self.nodes:
            if node.name in n.inputs and n is not node:
                return n
        return None

    def dim_node(self, name: str) -> Optional[DimensionNode]:
        for d in self.dim_nodes:
            if d.name == name:
                return d
        return None


@dataclass(kw_only=True)
class Package:
    """Several views in one CSN file plus the remainder (kind:context, sharing, ...)."""
    views: list = field(default_factory=list)
    defs_extra: dict = field(default_factory=dict)     # definitions without uiModel (context, tables, ...)
    top_extra: dict = field(default_factory=dict)      # sharing, editorData, releaseContractDefinitions, version, meta, ...
    editor_extra: dict = field(default_factory=dict)   # editorSettings entries without uiModel (foreign objects)
