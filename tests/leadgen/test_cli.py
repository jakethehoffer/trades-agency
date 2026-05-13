from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from trades_agency.leadgen.cli import cli
from trades_agency.leadgen.models import Lead, LeadSource


def test_scan_help_lists_options(fake_api_key: str, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    result = runner.invoke(cli, ["scan", "--help"])
    assert result.exit_code == 0
    assert "--city" in result.output
    assert "--skip-yelp" in result.output
    assert "--skip-enrich" in result.output
    assert "--categories" in result.output


def test_scan_calls_pipeline_with_defaults(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient") as MockGoogle, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.scan.return_value = MagicMock(
            total_fetched=10, unique_in_db=8, enriched_count=5, scraped_count=4, errors={}
        )
        instance.export_csv.return_value = 8
        store_inst = MockStore.return_value
        store_inst.count.return_value = 8

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "leads.csv"
        result = runner.invoke(cli, [
            "scan", "--db", str(db), "--csv", str(csv_out), "-v",
        ])

        assert result.exit_code == 0, result.output
        # Default uses all 10 categories
        call_kwargs = instance.scan.call_args.kwargs
        assert len(call_kwargs["categories"]) == 10
        assert call_kwargs["city"] == "Toronto"
        assert call_kwargs["enrich"] is True
        assert call_kwargs["use_yelp"] is True


def test_scan_respects_skip_flags_and_categories_override(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.scan.return_value = MagicMock(
            total_fetched=2, unique_in_db=2, enriched_count=0, scraped_count=0, errors={}
        )
        instance.export_csv.return_value = 2
        store_inst = MockStore.return_value
        store_inst.count.return_value = 2

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "leads.csv"
        result = runner.invoke(cli, [
            "scan", "--db", str(db), "--csv", str(csv_out),
            "--skip-yelp", "--skip-enrich",
            "--categories", "HVAC contractor,Plumber",
        ])

        assert result.exit_code == 0, result.output
        call_kwargs = instance.scan.call_args.kwargs
        assert call_kwargs["categories"] == ["HVAC contractor", "Plumber"]
        assert call_kwargs["enrich"] is False
        assert call_kwargs["use_yelp"] is False


def test_score_help_lists_options(fake_api_key: str, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    result = runner.invoke(cli, ["score", "--help"])
    assert result.exit_code == 0
    assert "--db" in result.output
    assert "--csv" in result.output
    assert "--qualified-only" in result.output


def test_score_calls_pipeline_score_and_export(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.score.return_value = MagicMock(
            total_leads=10, deduped_groups=9,
            qualified_count=5, lane1_count=3, lane3_count=2,
        )
        instance.export_scored_csv.return_value = 10
        store_inst = MockStore.return_value
        store_inst.count.return_value = 10

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "scored.csv"
        result = runner.invoke(cli, [
            "score", "--db", str(db), "--csv", str(csv_out), "-v",
        ])

        assert result.exit_code == 0, result.output
        instance.score.assert_called_once()
        # qualified_only default is False
        export_call = instance.export_scored_csv.call_args
        assert export_call.kwargs.get("qualified_only") is False


def test_score_passes_qualified_only_flag(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.score.return_value = MagicMock(
            total_leads=2, deduped_groups=2,
            qualified_count=1, lane1_count=1, lane3_count=0,
        )
        instance.export_scored_csv.return_value = 1
        store_inst = MockStore.return_value
        store_inst.count.return_value = 2

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "scored.csv"
        result = runner.invoke(cli, [
            "score", "--db", str(db), "--csv", str(csv_out), "--qualified-only",
        ])

        assert result.exit_code == 0, result.output
        export_call = instance.export_scored_csv.call_args
        assert export_call.kwargs.get("qualified_only") is True


def test_score_does_not_require_google_api_key(tmp_path, monkeypatch):
    """score CLI must run even when GOOGLE_PLACES_API_KEY is unset."""
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    # Stub load_dotenv so a real .env doesn't re-populate the key
    monkeypatch.setattr(
        "trades_agency.leadgen.sources.google_places.load_dotenv",
        lambda *a, **kw: None,
    )
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.score.return_value = MagicMock(
            total_leads=1, deduped_groups=1,
            qualified_count=1, lane1_count=1, lane3_count=0,
        )
        instance.export_scored_csv.return_value = 1
        store_inst = MockStore.return_value
        store_inst.count.return_value = 1

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "scored.csv"
        result = runner.invoke(cli, [
            "score", "--db", str(db), "--csv", str(csv_out),
        ])

        assert result.exit_code == 0, result.output
        # Pipeline was constructed with client=None (no GooglePlacesClient instantiation)
        ctor_kwargs = MockPipeline.call_args.kwargs
        ctor_args = MockPipeline.call_args.args
        # client may be passed positionally or as kwarg
        client_arg = ctor_kwargs.get("client", ctor_args[0] if ctor_args else None)
        assert client_arg is None


def test_scan_enable_yelp_profiles_flag(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.scan.return_value = MagicMock(
            total_fetched=0, unique_in_db=0, enriched_count=0, scraped_count=0, errors={},
        )
        instance.export_csv.return_value = 0
        store_inst = MockStore.return_value
        store_inst.count.return_value = 0

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "leads.csv"
        result = runner.invoke(cli, [
            "scan", "--db", str(db), "--csv", str(csv_out),
            "--enable-yelp-profiles",
        ])

        assert result.exit_code == 0, result.output
        call_kwargs = instance.scan.call_args.kwargs
        assert call_kwargs["follow_yelp_profiles"] is True


def test_draft_help_lists_options(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    runner = CliRunner()
    result = runner.invoke(cli, ["draft", "--help"])
    assert result.exit_code == 0
    assert "--db" in result.output
    assert "--csv" in result.output
    assert "--max-leads" in result.output
    assert "--regenerate" in result.output
    assert "--dry-run" in result.output


def test_draft_dry_run_does_not_call_anthropic(tmp_path, monkeypatch):
    """--dry-run prints prompts for first 3 leads but never invokes Claude."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "TEST")
    runner = CliRunner()
    db = tmp_path / "leads.db"
    csv_out = tmp_path / "outreach.csv"
    with patch("trades_agency.leadgen.cli.generate_sms_draft") as MockGen, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        # Stub LeadStore.all() to return one qualified Lane 1 lead
        lead = Lead(
            place_id="g1",
            name="Acme",
            category="HVAC contractor",
            city="Toronto",
            source=LeadSource.GOOGLE_PLACES,
            phone="+14165551234",
            rating=4.5,
            review_count=120,
        )
        store_inst = MockStore.return_value
        store_inst.all.return_value = iter([lead])
        store_inst.get_score.return_value = {
            "lane": "lane1", "score": 85, "qualified": True,
        }
        store_inst.get_enrichment.return_value = None
        store_inst.get_outreach_draft.return_value = None
        store_inst.count.return_value = 1

        result = runner.invoke(cli, [
            "draft", "--db", str(db), "--csv", str(csv_out),
            "--max-leads", "5", "--dry-run",
        ])

        assert result.exit_code == 0, result.output
        MockGen.assert_not_called()


def test_draft_skips_cached_leads_unless_regenerate(tmp_path, monkeypatch):
    """Default behavior: leads with existing drafts are skipped (no API call).
    --regenerate forces regeneration."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "TEST")
    runner = CliRunner()
    db = tmp_path / "leads.db"
    csv_out = tmp_path / "outreach.csv"
    with patch("trades_agency.leadgen.cli.generate_sms_draft") as MockGen, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        lead = Lead(
            place_id="g1",
            name="Acme",
            category="HVAC contractor",
            city="Toronto",
            source=LeadSource.GOOGLE_PLACES,
            phone="+14165551234",
            rating=4.5,
            review_count=120,
        )
        store_inst = MockStore.return_value
        store_inst.all.return_value = iter([lead])
        store_inst.get_score.return_value = {
            "lane": "lane1", "score": 85, "qualified": True,
        }
        store_inst.get_enrichment.return_value = None
        # Cached draft present — should skip generation
        store_inst.get_outreach_draft.return_value = {
            "place_id": "g1", "lane": "lane1", "sms_body": "cached",
            "model_id": "m1", "generated_at": "2026-01-01T00:00:00+00:00",
        }
        store_inst.count.return_value = 1

        result = runner.invoke(cli, [
            "draft", "--db", str(db), "--csv", str(csv_out),
            "--max-leads", "5",
        ])

        assert result.exit_code == 0, result.output
        MockGen.assert_not_called()

        # With --regenerate, the API should be called even though a draft exists
        MockGen.return_value = "Regenerated SMS body."
        store_inst.all.return_value = iter([lead])  # reset iterator
        result2 = runner.invoke(cli, [
            "draft", "--db", str(db), "--csv", str(csv_out),
            "--max-leads", "5", "--regenerate",
        ])
        assert result2.exit_code == 0, result2.output
        MockGen.assert_called_once()
