from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from trades_agency.leadgen.cli import cli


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


def test_scan_skip_yelp_profiles_flag(fake_api_key: str, tmp_path, monkeypatch):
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
            "--skip-yelp-profiles",
        ])

        assert result.exit_code == 0, result.output
        call_kwargs = instance.scan.call_args.kwargs
        assert call_kwargs["follow_yelp_profiles"] is False
