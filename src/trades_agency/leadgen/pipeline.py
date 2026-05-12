from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .database import LeadStore
from .models import Lead


class LeadSourceClient(Protocol):
    def search(self, category: str, city: str) -> list[Lead]: ...


@dataclass
class RunResult:
    fetched: int
    stored: int


CSV_COLUMNS = [
    "place_id",
    "name",
    "category",
    "city",
    "phone",
    "website",
    "address",
    "rating",
    "review_count",
    "source",
    "fetched_at",
]


class LeadPipeline:
    def __init__(self, client: LeadSourceClient, store: LeadStore) -> None:
        self.client = client
        self.store = store

    def run(self, category: str, city: str) -> RunResult:
        leads = self.client.search(category=category, city=city)
        stored = sum(self.store.upsert(lead) for lead in leads)
        return RunResult(fetched=len(leads), stored=stored)

    def export_csv(self, out_path: Path) -> int:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        n = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for lead in self.store.all():
                writer.writerow({
                    "place_id": lead.place_id,
                    "name": lead.name,
                    "category": lead.category,
                    "city": lead.city,
                    "phone": lead.phone or "",
                    "website": lead.website or "",
                    "address": lead.address or "",
                    "rating": "" if lead.rating is None else lead.rating,
                    "review_count": lead.review_count,
                    "source": lead.source.value,
                    "fetched_at": lead.fetched_at.isoformat(),
                })
                n += 1
        return n
