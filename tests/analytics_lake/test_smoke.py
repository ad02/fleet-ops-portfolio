def test_modules_import():
    import importlib
    for mod in ("analytics_lake.query", "analytics_lake.discover", "analytics_lake.oauth"):
        importlib.import_module(mod)


def test_no_hardcoded_secret():
    from pathlib import Path
    src = Path("analytics_lake/oauth.py").read_text(encoding="utf-8")
    assert "GOCSPX-" not in src, "OAuth client secret must not be hardcoded"
