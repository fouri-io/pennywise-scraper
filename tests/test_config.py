"""Config loading — target roles, watch/control split, startup-test defaults."""
import textwrap

from pennywise.config import load

CONFIG = textwrap.dedent("""
    targets:
      - {key: pennywise, label: "Pennywise", query: "pennywise animatronic", role: watch,
         match: {name_all: ["Animatronic"], name_any: ["Pennywise"], license_any: ["It"]}}
      - {key: valak, label: "Valak", query: "valak animatronic", role: control,
         match: {name_all: ["animatronic"], name_any: ["valak"]}}
      - {key: artless, label: "Default role", query: "x animatronic",
         match: {name_all: ["animatronic"], name_any: ["x"]}}
    startup_test: {enabled: true, target: valak}
    ntfy: {server: "https://ntfy.sh", topic_env: "NOPE_UNSET"}
""")


def _write(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(CONFIG)
    return p


def test_roles_parse_and_default(tmp_path):
    cfg = load(_write(tmp_path))
    assert cfg.target_by_key("valak").is_control
    assert not cfg.target_by_key("pennywise").is_control
    assert cfg.target_by_key("artless").role == "watch"   # default


def test_watch_targets_excludes_controls(tmp_path):
    cfg = load(_write(tmp_path))
    keys = [t.key for t in cfg.watch_targets()]
    assert keys == ["pennywise", "artless"]   # valak (control) excluded


def test_startup_test_config(tmp_path):
    cfg = load(_write(tmp_path))
    assert cfg.startup_test.enabled is True
    assert cfg.startup_test.target == "valak"


def test_match_terms_lowercased(tmp_path):
    cfg = load(_write(tmp_path))
    rule = cfg.target_by_key("pennywise").match
    assert rule.name_all == ["animatronic"]
    assert rule.license_any == ["it"]


def test_ntfy_topic_none_when_env_unset(tmp_path):
    cfg = load(_write(tmp_path))
    assert cfg.ntfy_topic is None   # NOPE_UNSET isn't in the environment
