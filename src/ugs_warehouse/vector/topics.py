"""Topic primitives.

A `Topic` = either:
  * a `{schema}.{layer}_current` Postgres serving table (Lane A, `backend="postgres"`), or
  * a `{schema}.{layer}` DuckLake table (Lane B, `backend="ducklake"`).

There is no hard-coded topic registry: topics are discovered at runtime via `source.discover()` or
carried in the Pub/Sub trigger payload, so adding a new upstream table is zero-config here.

`MART_SCHEMAS` (Postgres) and `DUCKLAKE_SCHEMAS` (DuckLake) are the small lists of schemas
discovery scans.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Literal

from ..core import identifiers

# The dbt serving schemas discovery scans. Must match the real Postgres schema names
# (per dataELT #418: it's `gengis`, not `gen_gis`). `gwportal` is omitted — it lives in a
# separate DB, so the mapping-db discovery sweep can't reach it (needs its own connection).
MART_SCHEMAS: tuple[str, ...] = (
    "hazards", "emp", "gengis", "wetlands", "mapping", "geochron", "boreholes", "gwportal", "ufn",
)

# Lane B schemas whose authoritative tables live in DuckLake (written by dbt-duckdb in dataELT)
# rather than Postgres `*_current` tables (ugs-warehouse #51, #703).
DUCKLAKE_SCHEMAS: tuple[str, ...] = ("ufn",)

Backend = Literal["postgres", "ducklake"]
VALID_BACKENDS: tuple[str, ...] = ("postgres", "ducklake")

# Which serving-table generation to ingest: `_current` (public, default) or `_review` (gated,
# pre-release). The REVIEW build sets WAREHOUSE_TABLE_SUFFIX=_review AND the review output prefixes
# (WAREHOUSE_STAC_PREFIX=review/stac, …) so it discovers `_review` tables and writes the whole catalog
# under review/. Validated to `_<letters/underscores>` so it can be inlined into the discover LIKE.
TABLE_SUFFIX = os.environ.get("WAREHOUSE_TABLE_SUFFIX", "_current")
if not re.fullmatch(r"_[a-z_]+", TABLE_SUFFIX):
    TABLE_SUFFIX = "_current"

# The guard is on the type, not the SQL: `stem` also becomes a path, a GCS key, a tippecanoe argv
# and a STAC item id. `layer` arrives from the Pub/Sub payload with nothing else checking it.
IDENT_RE = identifiers.IDENT_RE  # re-export: defined here before core/identifiers.py


@dataclass(frozen=True)
class Topic:
    layer: str   # `_current` table name (Postgres) or bare table name (DuckLake)
    schema: str  # Postgres / dbt mart schema or DuckLake schema (= warehouse partition root)
    backend: Backend = "postgres"

    def __post_init__(self) -> None:
        """Reject anything that is not a bare SQL identifier (see IDENT_RE), on every construction
        path — `parse`, `from_pubsub`, `discover`.

        The `isinstance` check matters: `from_pubsub` only tests truthiness, so a payload carrying
        a non-string `topic` would otherwise raise TypeError out of the regex, and the service
        catches only ValueError.
        """
        if self.backend not in VALID_BACKENDS:
            raise ValueError(
                f"topic backend must be one of {VALID_BACKENDS}; got {self.backend!r}"
            )
        for name, value in (("schema", self.schema), ("layer", self.layer)):
            identifiers.require_identifier(f"topic {name}", value)
        # Postgres topics must end in TABLE_SUFFIX so `removesuffix` is injective and a public
        # build cannot be pointed at a `_review` table. Lane B DuckLake tables have no `_current`
        # suffix — their table name IS the stem.
        if self.backend == "postgres":
            if not self.layer.endswith(TABLE_SUFFIX) or len(self.layer) == len(TABLE_SUFFIX):
                raise ValueError(
                    f"topic layer must be a non-empty name ending in {TABLE_SUFFIX!r}; "
                    f"got {self.layer!r}"
                )

    @property
    def stem(self) -> str:
        """Bare topic name, the serving suffix (`_current`/`_review`) stripped on Postgres topics —
        so a review layer gets the SAME artifact stem as its public counterpart."""
        if self.backend == "ducklake":
            return self.layer
        return self.layer.removesuffix(TABLE_SUFFIX)

    @property
    def fqn(self) -> str:
        return f"{self.schema}.{self.layer}"

    @property
    def cli_spec(self) -> str:
        """Round-trippable argument for `Topic.parse` / `--topic`."""
        return f"ducklake:{self.fqn}" if self.backend == "ducklake" else self.fqn

    @classmethod
    def parse(cls, dotted: str) -> "Topic":
        """Parse `schema.layer_current` (Postgres) or `ducklake:schema.layer` (DuckLake)."""
        backend: Backend = "postgres"
        spec = dotted
        if ":" in dotted:
            prefix, spec = dotted.split(":", 1)
            if prefix not in VALID_BACKENDS:
                raise ValueError(
                    f"topic backend prefix must be one of {VALID_BACKENDS} (got {prefix!r})"
                )
            backend = prefix  # type: ignore[assignment]
        if "." not in spec:
            raise ValueError(
                f"topic must be 'schema.layer_current' or 'ducklake:schema.layer' (got {dotted!r})"
            )
        schema, layer = spec.split(".", 1)
        return cls(layer=layer, schema=schema, backend=backend)


def from_pubsub(payload: dict) -> Topic:
    """Build a Topic from a publish-event payload `{schema, topic[, backend]}`."""
    schema = payload.get("schema")
    layer = payload.get("topic") or payload.get("layer")
    backend = payload.get("backend") or "postgres"
    if not schema or not layer:
        raise ValueError(f"payload missing schema/topic: {payload}")
    return Topic(layer=layer, schema=schema, backend=backend)


