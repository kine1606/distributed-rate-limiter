"""Immutable price and credit terms shared by pricing and checkout."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .credits import MAX_CREDIT_TENTHS, TARIFF_ID


DEFAULT_CATALOG = Path(__file__).resolve().with_name("packs.json")


class Pack(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    package_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
    version: Annotated[int, Field(gt=0, le=MAX_CREDIT_TENTHS)]
    credits: Annotated[int, Field(gt=0, le=MAX_CREDIT_TENTHS // 10)]
    amount_minor: Annotated[int, Field(gt=0, le=MAX_CREDIT_TENTHS)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    tariff_id: Literal["luna-standard-v1"] = TARIFF_ID
    published: bool
    max_purchases_per_workspace: Annotated[int, Field(gt=0, le=MAX_CREDIT_TENTHS)] | None = None


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    packs: tuple[Pack, ...]

    @model_validator(mode="after")
    def validate_versions(self):
        versions = set()
        published = set()
        for pack in self.packs:
            version = (pack.package_id, pack.version)
            if version in versions:
                raise ValueError(f"duplicate pack version {pack.package_id}/{pack.version}")
            versions.add(version)
            if pack.published:
                if pack.package_id in published:
                    raise ValueError(f"multiple published versions for {pack.package_id}")
                published.add(pack.package_id)
        return self

    @classmethod
    def load(cls, path: Path):
        return cls.model_validate_json(path.read_bytes())

    def public(self):
        return [pack.model_dump(exclude={"published"}) for pack in self.packs if pack.published]
