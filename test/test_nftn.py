"""Unit tests. Run with: python3 -m unittest discover -s test"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))

from nftn import labels  # noqa: E402
from nftn.config import Config, parse_yaml  # noqa: E402
from nftn.icons import Resolver  # noqa: E402
from nftn.renamer import Renamer  # noqa: E402
from nftn.state import Store  # noqa: E402

DEFAULTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "defaults.yml"
)


def config(**overrides):
    """A Config backed by the real defaults, with config-section overrides."""
    base = Config.load(default_path=DEFAULTS, user_path=False)
    base.user = {"config": {k.replace("_", "-"): str(v) for k, v in overrides.items()}}
    return base


class ParseYamlTest(unittest.TestCase):
    def test_sections_and_quotes(self):
        parsed = parse_yaml('config:\n  show-name: "auto"\n\nicons:\n  vim: ""\n')
        self.assertEqual(parsed["config"]["show-name"], "auto")
        self.assertEqual(parsed["icons"]["vim"], "")

    def test_strips_trailing_comment_but_keeps_hash_icon(self):
        parsed = parse_yaml("config:\n  fallback-icon: ? # the default\nicons:\n  csharp: #\n")
        self.assertEqual(parsed["config"]["fallback-icon"], "?")
        self.assertEqual(parsed["icons"]["csharp"], "#")

    def test_ignores_comments_and_blank_lines(self):
        parsed = parse_yaml("# header\n\nconfig:\n  # note\n  show-name: true\n")
        self.assertEqual(parsed["config"], {"show-name": "true"})


class ConfigTest(unittest.TestCase):
    def test_user_overrides_default(self):
        merged = Config(user={"config": {"fallback-icon": "!"}}, defaults={"config": {"fallback-icon": "?"}})
        self.assertEqual(merged.get("config", "fallback-icon"), "!")

    def test_falls_back_when_user_omits_key(self):
        merged = Config(user={"config": {}}, defaults={"config": {"fallback-icon": "?"}})
        self.assertEqual(merged.get("config", "fallback-icon"), "?")

    def test_section_merges_icon_maps(self):
        merged = Config(user={"icons": {"vim": "V"}}, defaults={"icons": {"vim": "x", "top": "T"}})
        self.assertEqual(merged.section("icons"), {"vim": "V", "top": "T"})

    def test_tristate(self):
        self.assertEqual(config(show_name="auto").tristate("show-name"), "auto")
        self.assertIs(config(show_name="true").tristate("show-name"), True)
        self.assertIs(config(show_name="false").tristate("show-name"), False)

    def test_option_treats_null_as_unset(self):
        self.assertEqual(config(multi_pane_icon="null").option("multi-pane-icon"), "")


class ResolverTest(unittest.TestCase):
    def setUp(self):
        self.resolver = Resolver(config())

    def test_known_command(self):
        icon, fallback = self.resolver.resolve(processes=[{"name": "nvim"}])
        self.assertEqual(icon, self.resolver.icons["nvim"])
        self.assertFalse(fallback)

    def test_unknown_command_falls_back(self):
        icon, fallback = self.resolver.resolve(processes=[{"name": "definitely-not-a-tool"}])
        self.assertEqual(icon, "?")
        self.assertTrue(fallback)

    def test_innermost_process_wins(self):
        # herdr lists the foreground group innermost first: `man ls` reports
        # the pager ahead of the shells that launched it.
        icon, _ = self.resolver.resolve(
            processes=[{"name": "less"}, {"name": "bash"}, {"name": "bash"}]
        )
        self.assertEqual(icon, self.resolver.icons["less"])

    def test_shell_shows_through_when_it_is_the_foreground(self):
        icon, _ = self.resolver.resolve(processes=[{"name": "zsh"}])
        self.assertEqual(icon, self.resolver.icons["zsh"])

    def test_argv0_preferred_when_it_has_an_icon(self):
        icon, _ = self.resolver.resolve(processes=[{"name": "node", "argv0": "/opt/bin/npm"}])
        self.assertEqual(icon, self.resolver.icons["npm"])

    def test_argv0_ignored_when_unknown(self):
        icon, _ = self.resolver.resolve(processes=[{"name": "node", "argv0": "some-wrapper"}])
        self.assertEqual(icon, self.resolver.icons["node"])

    def test_wrapper_unwrapped(self):
        icon, _ = self.resolver.resolve(processes=[{"name": "env", "argv": ["env", "htop"]}])
        self.assertEqual(icon, self.resolver.icons["htop"])

    def test_agent_beats_process(self):
        icon, _ = self.resolver.resolve(agent="claude", processes=[{"name": "node"}])
        self.assertEqual(icon, self.resolver.agents["claude"])

    def test_unknown_agent_uses_agent_fallback(self):
        icon, fallback = self.resolver.resolve(agent="brand-new-agent", processes=[{"name": "node"}])
        self.assertEqual(icon, config().option("agent-fallback-icon"))
        self.assertFalse(fallback)

    def test_agent_ignored_when_disabled(self):
        resolver = Resolver(config(prefer_agent_icons="false"))
        icon, _ = resolver.resolve(agent="claude", processes=[{"name": "node"}])
        self.assertEqual(icon, resolver.icons["node"])

    def test_sem_version_icon(self):
        resolver = Resolver(config(sem_version_icon="V"))
        icon, _ = resolver.resolve(processes=[{"name": "unknown"}], label="1.2.3")
        self.assertEqual(icon, "V")

    def test_vocabulary_includes_fallback_and_agents(self):
        vocabulary = self.resolver.vocabulary()
        self.assertIn("?", vocabulary)
        self.assertIn(self.resolver.agents["claude"], vocabulary)
        self.assertNotIn("", vocabulary)


class LabelTest(unittest.TestCase):
    def test_auto_label_detection(self):
        self.assertTrue(labels.is_auto_label("3", 3))
        self.assertFalse(labels.is_auto_label("logs", 3))

    def test_strip_icons_removes_our_glyphs_only(self):
        self.assertEqual(labels.strip_icons("V logs", {"V"}), "logs")
        self.assertEqual(labels.strip_icons("logs V", {"V"}), "logs")
        self.assertEqual(labels.strip_icons("my logs", {"V"}), "my logs")

    def test_base_label_trusts_remembered_when_unchanged(self):
        tab = {"label": "V logs", "number": 2}
        remembered = {"base": "logs", "applied": "V logs"}
        self.assertEqual(labels.base_label(tab, remembered, {"V"}), "logs")

    def test_base_label_follows_manual_rename(self):
        tab = {"label": "deploy", "number": 2}
        remembered = {"base": "logs", "applied": "V logs"}
        self.assertEqual(labels.base_label(tab, remembered, {"V"}), "deploy")

    def test_base_label_falls_back_to_number(self):
        tab = {"label": "V", "number": 4}
        self.assertEqual(labels.base_label(tab, None, {"V"}), "4")

    def test_compose_auto_drops_the_tab_number(self):
        self.assertEqual(labels.compose("V", "4", config(), is_auto=True), "V")

    def test_compose_auto_keeps_a_real_name(self):
        self.assertEqual(labels.compose("V", "logs", config(), is_auto=False), "V logs")

    def test_compose_show_name_false(self):
        self.assertEqual(labels.compose("V", "logs", config(show_name="false")), "V")

    def test_compose_show_name_true_keeps_number(self):
        self.assertEqual(labels.compose("V", "4", config(show_name="true"), is_auto=True), "V 4")

    def test_compose_icon_on_the_right(self):
        self.assertEqual(labels.compose("V", "logs", config(icon_position="right")), "logs V")

    def test_compose_multi_pane_prefix(self):
        composed = labels.compose("V", "logs", config(multi_pane_icon="M"), pane_count=2)
        self.assertEqual(composed, "M V logs")

    def test_compose_always_show_fallback_name(self):
        cfg = config(show_name="false", always_show_fallback_name="true")
        self.assertEqual(labels.compose("?", "logs", cfg, is_fallback=True), "? logs")


class FakeConnection:
    """Stands in for a herdr socket connection."""

    def __init__(self, tabs, panes, layouts=None, processes=None):
        self.snapshot_data = {"tabs": tabs, "panes": panes, "layouts": layouts or []}
        self.processes = processes or {}
        self.renames = []

    def snapshot(self):
        return self.snapshot_data

    def process_info(self, pane_id):
        return {"foreground_processes": self.processes.get(pane_id, [])}

    def rename_tab(self, tab_id, label):
        self.renames.append((tab_id, label))
        for tab in self.snapshot_data["tabs"]:
            if tab["tab_id"] == tab_id:
                tab["label"] = label
        return {}


class RenamerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["HERDR_PLUGIN_STATE_DIR"] = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.environ.pop, "HERDR_PLUGIN_STATE_DIR", None)

    def build(self, connection, cfg=None):
        cfg = cfg or config()
        store = Store(os.path.join(self.tmp.name, "session.sock"))
        return Renamer(connection, cfg, Resolver(cfg), store), store

    def test_auto_tab_becomes_just_an_icon(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        vim = renamer.resolver.icons["vim"]
        self.assertEqual(connection.renames, [("w1:t1", vim)])

    def test_named_tab_keeps_its_name(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "logs", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        vim = renamer.resolver.icons["vim"]
        self.assertEqual(connection.renames, [("w1:t1", "{} logs".format(vim))])

    def test_second_pass_is_idempotent(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "logs", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        renamer.refresh()
        self.assertEqual(len(connection.renames), 1)

    def test_icon_not_doubled_after_the_command_changes(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "logs", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        connection.processes["w1:p1"] = [{"name": "htop"}]
        renamer.refresh()
        htop = renamer.resolver.icons["htop"]
        self.assertEqual(connection.snapshot_data["tabs"][0]["label"], "{} logs".format(htop))

    def test_manual_rename_becomes_the_new_base(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "logs", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, store = self.build(connection)
        renamer.refresh()
        connection.snapshot_data["tabs"][0]["label"] = "deploy"
        renamer.refresh()
        vim = renamer.resolver.icons["vim"]
        self.assertEqual(connection.snapshot_data["tabs"][0]["label"], "{} deploy".format(vim))
        self.assertEqual(store.get("w1:t1")["base"], "deploy")

    def test_layout_focus_picks_the_pane(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 2}],
            panes=[
                {"pane_id": "w1:p1", "tab_id": "w1:t1"},
                {"pane_id": "w1:p2", "tab_id": "w1:t1"},
            ],
            layouts=[{"tab_id": "w1:t1", "focused_pane_id": "w1:p2"}],
            processes={"w1:p1": [{"name": "vim"}], "w1:p2": [{"name": "htop"}]},
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        self.assertEqual(connection.renames, [("w1:t1", renamer.resolver.icons["htop"])])

    def test_agent_pane_skips_the_process_lookup(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1", "agent": "claude"}],
            processes={"w1:p1": [{"name": "node"}]},
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        self.assertEqual(connection.renames, [("w1:t1", renamer.resolver.agents["claude"])])

    def test_rename_auto_tabs_only_leaves_named_tabs_alone(self):
        connection = FakeConnection(
            tabs=[
                {"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 1},
                {"tab_id": "w1:t2", "number": 2, "label": "logs", "pane_count": 1},
            ],
            panes=[
                {"pane_id": "w1:p1", "tab_id": "w1:t1"},
                {"pane_id": "w1:p2", "tab_id": "w1:t2"},
            ],
            processes={"w1:p1": [{"name": "vim"}], "w1:p2": [{"name": "vim"}]},
        )
        renamer, _ = self.build(connection, config(rename_auto_tabs_only="true"))
        renamer.refresh()
        self.assertEqual([tab_id for tab_id, _ in connection.renames], ["w1:t1"])

    def test_rename_auto_tabs_only_keeps_updating_tabs_it_owns(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, _ = self.build(connection, config(rename_auto_tabs_only="true"))
        renamer.refresh()
        connection.processes["w1:p1"] = [{"name": "htop"}]
        renamer.refresh()
        self.assertEqual(connection.snapshot_data["tabs"][0]["label"], renamer.resolver.icons["htop"])

    def test_restore_puts_labels_back(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "logs", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, store = self.build(connection)
        renamer.refresh()
        renamer.restore()
        self.assertEqual(connection.snapshot_data["tabs"][0]["label"], "logs")
        self.assertIsNone(store.get("w1:t1"))

    def test_closed_tabs_are_pruned_from_state(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 1}],
            panes=[{"pane_id": "w1:p1", "tab_id": "w1:t1"}],
            processes={"w1:p1": [{"name": "vim"}]},
        )
        renamer, store = self.build(connection)
        renamer.refresh()
        connection.snapshot_data["tabs"] = []
        connection.snapshot_data["panes"] = []
        renamer.refresh()
        self.assertEqual(store.tabs, {})

    def test_tab_without_panes_is_skipped(self):
        connection = FakeConnection(
            tabs=[{"tab_id": "w1:t1", "number": 1, "label": "1", "pane_count": 0}],
            panes=[],
        )
        renamer, _ = self.build(connection)
        renamer.refresh()
        self.assertEqual(connection.renames, [])


if __name__ == "__main__":
    unittest.main()
