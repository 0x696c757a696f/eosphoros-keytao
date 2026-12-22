from __future__ import annotations

import os
import re
import tempfile
import unittest
import urllib.error
from copy import deepcopy
from collections import defaultdict
from pathlib import Path
from unittest import mock

from tools.sync_upstream_dictionaries import (
    GeneratedRow,
    PINYIN_PREFIX_OVERRIDES,
    RIME_WANXIANG_FILES,
    SourceRow,
    build_bible_name_rows,
    build_english_rows,
    build_emoji_extra,
    build_ice_rows,
    build_wanxiang_rows,
    build_xmjd6_rows,
    drop_missing_source_files,
    ice_low_value_reason,
    is_likely_medicine_name,
    wanxiang_low_value_reason,
    load_lock,
    normalize_pinyin_syllable,
    prune_ice_collisions,
    render_danzi,
    report_frozen_source,
    shrunken_outputs,
    verify_generated_hashes,
    verify_generated_state,
)
from tools.eosphoros_codes import code_candidates_from_full_codes, iter_dictionary_rows
from tools import upstream_sources
from tools.upstream_sources import raw_url, read_source


ROOT = Path(__file__).resolve().parents[1]
DICT_DIR = ROOT / "dicts" / "eosphoros"


def source_text(*rows: str) -> str:
    return "# Rime dictionary\n---\nname: fixture\n...\n" + "\n".join(rows) + "\n"


class UpstreamDictionaryTests(unittest.TestCase):
    def test_upstream_lock_date_matches_the_repository_version(self) -> None:
        lock = load_lock()
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(lock["generated_on"], version)

    def test_upstream_source_adapter_supports_pinned_urls_and_local_checkouts(self) -> None:
        source = {
            "repository": "example/project",
            "commit": "a" * 40,
        }
        self.assertEqual(
            raw_url(source, "dicts/base.dict.yaml"),
            "https://raw.githubusercontent.com/example/project/"
            + "a" * 40
            + "/dicts/base.dict.yaml",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fixture.txt").write_text("词条\n", encoding="utf-8")
            self.assertEqual(read_source(source, "fixture.txt", root), "词条\n")

    def test_branch_lookup_authenticates_and_survives_an_exhausted_api_quota(self) -> None:
        seen: list[dict[str, str]] = []

        def refuse(request: object, timeout: float = 90) -> bytes:
            seen.append(dict(request.header_items()))
            raise urllib.error.HTTPError(
                request.full_url, 403, "rate limit exceeded", None, None
            )

        completed = mock.Mock(stdout="0123abcd\trefs/heads/main\n")
        with (
            mock.patch.dict(os.environ, {"GH_TOKEN": "token-for-test"}),
            mock.patch.object(upstream_sources, "read_url", side_effect=refuse),
            mock.patch.object(
                upstream_sources.subprocess, "run", return_value=completed
            ) as run,
        ):
            commit = upstream_sources.resolve_ref("owner/name", "main")

        self.assertEqual(commit, "0123abcd")
        self.assertEqual(seen[0]["Authorization"], "Bearer token-for-test")
        self.assertEqual(
            run.call_args.args[0][-2:],
            ["https://github.com/owner/name.git", "refs/heads/main"],
        )

    def test_upstream_requests_retry_transient_failures_only(self) -> None:
        request = upstream_sources.urllib.request.Request("https://example.invalid/x")
        busy = urllib.error.HTTPError(request.full_url, 503, "busy", None, None)
        missing = urllib.error.HTTPError(request.full_url, 404, "gone", None, None)
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"ok"

        with (
            mock.patch.object(upstream_sources.time, "sleep") as sleep,
            mock.patch.object(
                upstream_sources.OPENER,
                "open",
                side_effect=[busy, TimeoutError(), response],
            ),
        ):
            self.assertEqual(upstream_sources.read_url(request), b"ok")
        self.assertEqual(sleep.call_count, 2)

        with (
            mock.patch.object(upstream_sources.time, "sleep") as sleep,
            mock.patch.object(
                upstream_sources.OPENER, "open", side_effect=missing
            ) as opened,
            self.assertRaises(urllib.error.HTTPError),
        ):
            upstream_sources.read_url(request)
        self.assertEqual(opened.call_count, 1)
        sleep.assert_not_called()

    def test_api_token_is_not_forwarded_to_another_host(self) -> None:
        handler = upstream_sources._KeepTokenOnGitHub()
        request = upstream_sources.urllib.request.Request(
            "https://api.github.com/repos/owner/name/releases/assets/1",
            headers={"Authorization": "Bearer token-for-test", "User-Agent": "x"},
        )
        elsewhere = handler.redirect_request(
            request, None, 302, "Found", {}, "https://objects.example.invalid/blob"
        )
        same_host = handler.redirect_request(
            request, None, 302, "Found", {}, "https://api.github.com/other"
        )
        self.assertNotIn("Authorization", elsewhere.headers)
        self.assertIn("User-agent", elsewhere.headers)
        self.assertIn("Authorization", same_host.headers)

    def test_scheduled_sync_reuses_the_incremental_git_cache(self) -> None:
        workflow = (ROOT / ".github/workflows/sync-upstream-dictionaries.yml").read_text(
            encoding="utf-8"
        )
        self.assertRegex(
            workflow,
            r"uses: actions/cache@[0-9a-f]{40} # v6",
        )
        self.assertIn("path: .tmp/upstream-git-cache", workflow)
        self.assertIn("-CacheDirectory .tmp/upstream-git-cache", workflow)

    def test_data_dictionaries_live_below_dicts_eosphoros_with_rimetool_root_index(self) -> None:
        self.assertEqual(
            {path.name for path in ROOT.glob("*.dict.yaml")},
            {
                "eosphoros.cx.dict.yaml",
                "eosphoros.full.dict.yaml",
                "eosphoros.gbk.dict.yaml",
                "eosphoros.lite.dict.yaml",
                "eosphoros.standard.dict.yaml",
                "liangfen.dict.yaml",
                "pinyin_simp.dict.yaml",
            },
        )
        dictionary_dir = ROOT / "dicts" / "eosphoros"
        self.assertTrue((dictionary_dir / "pinyin_simp.dict.yaml").is_file())
        self.assertTrue((dictionary_dir / "liangfen.dict.yaml").is_file())
        main_schema = (ROOT / "eosphoros.schema.yaml").read_text(encoding="utf-8")
        self.assertIn("dictionary: eosphoros.full", main_schema)
        for schema_name in (
            "eosphoros.cx.schema.yaml",
            "eosphoros.gbk.schema.yaml",
            "pinyin_simp.schema.yaml",
            "liangfen.schema.yaml",
        ):
            self.assertTrue((ROOT / schema_name).is_file())
        self.assertIn("dependencies:", main_schema)
        for dictionary in ("eosphoros.cx", "eosphoros.gbk", "liangfen", "pinyin_simp"):
            self.assertIn(f"dictionary: {dictionary}", main_schema)
            helper_schema = (ROOT / f"{dictionary}.schema.yaml").read_text(
                encoding="utf-8"
            )
            self.assertIn(f"dictionary: {dictionary}", helper_schema)
        root_index = (ROOT / "eosphoros.full.dict.yaml").read_text(encoding="utf-8")
        import_block = root_index.split("import_tables:", 1)[1]
        first_import = next(
            line.strip() for line in import_block.splitlines() if line.startswith("  - ")
        )
        self.assertEqual(first_import, "- dicts/eosphoros/eosphoros.user")
        for dictionary in ("eosphoros.cx", "eosphoros.gbk", "liangfen", "pinyin_simp"):
            index = (ROOT / f"{dictionary}.dict.yaml").read_text(encoding="utf-8")
            self.assertIn(f"- dicts/eosphoros/{dictionary}", index)
        custom = (ROOT / "eosphoros.custom.yaml").read_text(encoding="utf-8")
        self.assertIn(
            "reverse_hint/pron_map_file: dicts/eosphoros/eosphoros.cx.dict.yaml",
            custom,
        )

    def test_tone_marked_pinyin_normalizes_without_losing_umlaut(self) -> None:
        self.assertEqual(normalize_pinyin_syllable("piàn"), "pian")
        self.assertEqual(normalize_pinyin_syllable("lǜ"), "lv")
        self.assertEqual(normalize_pinyin_syllable("nǚ"), "nv")

    def test_wanxiang_filter_keeps_specialist_terms_and_rejects_fragments(self) -> None:
        accepted = (
            SourceRow("吲哚美辛", ("yin", "duo", "mei", "xin"), 100, "yaopin", 0, 0),
            SourceRow("深静脉血栓", ("shen", "jing", "mai", "xue", "shuan"), 100, "yixue", 1, 0),
            SourceRow("乙烯醇", ("yi", "xi", "chun"), 100, "huaxue", 2, 0),
            SourceRow("杭州市", ("hang", "zhou", "shi"), 1000, "diming", 3, 0),
            SourceRow("台风海葵", ("tai", "feng", "hai", "kui"), 100, "taifeng", 4, 0),
            SourceRow("栗喉蜂虎", ("li", "hou", "feng", "hu"), 150, "wuzhong", 7, 0),
            SourceRow("周杰伦", ("zhou", "jie", "lun"), 2000, "yiren", 8, 0),
        )
        rejected = (
            SourceRow("氯化亚", ("lv", "hua", "ya"), 100, "huaxue", 2, 0),
            SourceRow("甲基己", ("jia", "ji", "ji"), 100, "huaxue", 2, 0),
            SourceRow("老师的", ("lao", "shi", "de"), 100000, "jichu", 6, 0),
            SourceRow("张伟", ("zhang", "wei"), 10000, "renming", 7, 0),
            SourceRow("艾蚜", ("ai", "ya"), 97, "wuzhong", 7, 0),
            SourceRow("雁形", ("yan", "xing"), 160, "wuzhong", 7, 0),
            SourceRow("李雨轩", ("li", "yu", "xuan"), 110, "yiren", 8, 0),
        )
        self.assertTrue(all(wanxiang_low_value_reason(row) is None for row in accepted))
        self.assertTrue(all(wanxiang_low_value_reason(row) for row in rejected))

    def test_wanxiang_sync_tracks_only_existing_upstream_files(self) -> None:
        lock = load_lock()
        self.assertEqual(
            lock["sources"]["rime_wanxiang"]["files"],
            [relative_path for _, relative_path in RIME_WANXIANG_FILES],
        )

    def test_removed_upstream_files_are_dropped_and_their_output_stays_locked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "dicts").mkdir()
            (root / "dicts" / "jichu.dict.yaml").write_text("", encoding="utf-8")
            source = {"files": ["dicts/yaopin.dict.yaml", "dicts/jichu.dict.yaml"]}
            self.assertEqual(
                drop_missing_source_files(source, root), ["dicts/yaopin.dict.yaml"]
            )
            self.assertEqual(source["files"], ["dicts/jichu.dict.yaml"])

        lock = load_lock()
        tracked = {name for name, _ in RIME_WANXIANG_FILES}
        for name in ("yaopin", "yixue", "huaxue", "taifeng", "diming", "mingren", "jichu"):
            target = f"dicts/eosphoros/eosphoros.wanxiang.{name}.dict.yaml"
            self.assertIn(target, lock["generated"], name)
            if name not in tracked:
                self.assertTrue((ROOT / target).is_file(), name)

    def test_frozen_upstream_files_are_reported_for_the_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "frozen.tsv"
            source = {"repository": "owner/names", "commit": "abc123", "files": ["names.tsv"]}
            self.assertEqual(drop_missing_source_files(source, Path(directory)), ["names.tsv"])
            self.assertEqual(source["files"], [])
            with mock.patch.dict(os.environ, {"EOSPHOROS_FROZEN_REPORT": str(report)}):
                report_frozen_source(source, "names.tsv")
            self.assertEqual(report.read_text(encoding="utf-8"), "owner/names\tabc123\tnames.tsv\n")

    def test_refresh_refuses_to_silently_empty_a_dictionary(self) -> None:
        previous = {"a": {"rows": 1000}, "b": {"rows": 1000}, "small": {"rows": 40}}
        current = {"a": {"rows": 400}, "b": {"rows": 700}, "small": {"rows": 0}}
        self.assertEqual(shrunken_outputs(previous, current), ["a: 1000 rows -> 400 rows"])

    def test_wanxiang_conversion_deduplicates_and_uses_free_stroke_codes(self) -> None:
        sources = {
            "yaopin": source_text("吲哚美辛\tyin duo mei xin\t100", "本地药\tben di yao\t99"),
            "yixue": source_text("深静脉血栓\tshen jing mai xue shuan\t100"),
            "huaxue": source_text("氯化亚\tlv hua ya\t100"),
            "diming": source_text(),
            "mingren": source_text(),
            "taifeng": source_text(),
            "jichu": source_text(),
        }
        chars = {
            "吲": ("yba",), "哚": ("dla",), "美": ("mwr",), "辛": ("xbo",),
            "深": ("ena",), "静": ("jko",), "脉": ("mda",), "血": ("xhr",), "栓": ("egr",),
        }
        prefixes = {
            "yin": "yb", "duo": "dl", "mei": "mw", "xin": "xb",
            "shen": "en", "jing": "jk", "mai": "md", "xue": "xh", "shuan": "eg",
        }
        rows, stats = build_wanxiang_rows(
            sources, chars, prefixes, {"本地药"}, {"ybmd": {"已有词"}}
        )
        self.assertEqual({row.word for row in rows}, {"吲哚美辛", "深静脉血栓"})
        self.assertEqual(stats["wanxiang_deduplicated_local"], 1)
        self.assertEqual(stats["wanxiang_skipped_low_value_incomplete"], 1)
        self.assertTrue(all(4 <= len(row.code) <= 6 for row in rows))

    def test_xmjd6_takes_only_new_upstream_words_on_free_codes(self) -> None:
        chars = {
            "甲": ("jsa", "jsav"), "乙": ("yka",), "丙": ("bgo",),
            "丁": ("dgu",), "戊": ("wve",), "己": ("jki",),
        }
        baseline = {
            "cizu": source_text("甲乙\tjsyk"),
            "fjcy": source_text("丁戊\tdgwv"),
        }
        current = {
            "cizu": source_text("甲乙\tjsyk", "丙丁\tbgdg", "甲丙\tjsbg", "本地\tbddk"),
            "fjcy": source_text("丁戊\tdgwv", "戊己\twvjke", "丙丁\tbgdg"),
        }
        rows, stats = build_xmjd6_rows(
            current, baseline, chars, {"本地"}, {"jsbg": {"已有词"}}
        )
        self.assertEqual(rows["cizu"], [("丙丁", "bgdg"), ("甲丙", "jsbga")])
        self.assertEqual(rows["fjcy"], [("戊己", "wvjke")])
        self.assertEqual(stats["xmjd6_added_upstream_cizu"], 3)
        self.assertEqual(stats["xmjd6_deduplicated"], 2)

    def test_bible_names_take_frequent_unknown_names_on_free_codes(self) -> None:
        chars = {
            "甲": ("jsa", "jsav"), "乙": ("yka",), "丙": ("bgo",), "丁": ("dgu",),
            "阿": ("xea", "xsa"), "某": ("mka", "mlb"),
        }
        table = "\n".join(
            (
                "和合本译名\t思高本译名\t替换次数",
                "甲‧乙\t丙‧丁\t9",
                "甲乙\t丙丁\t5",
                "阿乙\t阿丙\t4",
                "某乙\t某丙\t4",
                "本地\t乙丁\t3",
                "甲丙\t丁乙\t1",
            )
        )
        rows, stats = build_bible_name_rows(
            table, chars, {"本地"}, {"jsyk": {"已有词"}}
        )
        self.assertEqual(rows["cuv"], [("甲乙", "jsyka"), ("阿乙", "xsyk")])
        self.assertEqual(rows["sigao"], [("丙丁", "bgdg"), ("阿丙", "xsbg"), ("乙丁", "ykdg")])
        self.assertEqual(stats["bible_skipped_compound_cuv"], 1)
        self.assertEqual(stats["bible_skipped_unencodable_cuv"], 1)
        self.assertEqual(stats["bible_skipped_rare_sigao"], 1)
        self.assertEqual(stats["bible_existing_cuv"], 1)

    def test_bible_names_load_last_and_stay_out_of_lite(self) -> None:
        full = (ROOT / "eosphoros.full.dict.yaml").read_text(encoding="utf-8")
        standard = (ROOT / "eosphoros.standard.dict.yaml").read_text(encoding="utf-8")
        lite = (ROOT / "eosphoros.lite.dict.yaml").read_text(encoding="utf-8")
        self.assertLess(
            full.index("  - dicts/eosphoros/eosphoros.rere.fjcy"),
            full.index("  - dicts/eosphoros/eosphoros.bible.cuv"),
        )
        self.assertLess(
            full.index("  - dicts/eosphoros/eosphoros.bible.sigao"),
            full.index("  - dicts/eosphoros/eosphoros.en"),
        )
        self.assertIn("  - dicts/eosphoros/eosphoros.bible.sigao", standard)
        self.assertNotIn("  - dicts/eosphoros/eosphoros.bible", lite)

    def test_xmjd6_dictionaries_are_lowest_priority_and_profiled(self) -> None:
        full = (ROOT / "eosphoros.full.dict.yaml").read_text(encoding="utf-8")
        standard = (ROOT / "eosphoros.standard.dict.yaml").read_text(encoding="utf-8")
        lite = (ROOT / "eosphoros.lite.dict.yaml").read_text(encoding="utf-8")
        self.assertLess(
            full.index("  - dicts/eosphoros/eosphoros.fjcy\n"),
            full.index("  - dicts/eosphoros/eosphoros.rere.cizu"),
        )
        self.assertLess(
            full.index("  - dicts/eosphoros/eosphoros.rere.cizu"),
            full.index("  - dicts/eosphoros/eosphoros.rere.fjcy"),
        )
        self.assertIn("  - dicts/eosphoros/eosphoros.rere.cizu", standard)
        self.assertNotIn("eosphoros.rere.fjcy", standard)
        self.assertNotIn("eosphoros.rere", lite)

    def test_emoji_extra_adds_rime_ice_rows_without_overwriting_local_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            emoji_root = root / "opencc" / "eosphoros"
            emoji_root.mkdir(parents=True)
            (emoji_root / "eosphoros_emoji_chars.lua").write_text(
                'return {\n  ["笑"] = "😁",\n}\n', encoding="utf-8"
            )
            (emoji_root / "eosphoros_emoji_phrases_0.lua").write_text(
                'return {\n  ["你好"] = "👋",\n}\n', encoding="utf-8"
            )
            chars, index, phrases, stats = build_emoji_extra(
                "笑\t笑 😄\n你好\t你好 👋\n嗅\t嗅 👃\n熬夜\t熬夜 🫩\n",
                root,
                load_lock(),
            )

        self.assertNotIn('["笑"]', chars)
        self.assertNotIn('["你好"]', phrases)
        self.assertIn('["嗅"] = "嗅 👃"', chars)
        self.assertIn('["熬夜"] = "熬夜 🫩"', phrases)
        self.assertIn('["熬"] = "0"', index)
        self.assertEqual(stats["emoji_source_rows"], 4)
        self.assertEqual(stats["emoji_deduplicated_local"], 2)
        self.assertEqual(stats["emoji_extra_rows"], 2)

    def test_ice_slim_profile_only_removes_clear_long_tail_rows(self) -> None:
        def row(word: str, weight: int, source: str) -> SourceRow:
            return SourceRow(word, (), weight, source, 0, 0)

        self.assertIsNone(ice_low_value_reason(row("低频词", 1, "base")))
        self.assertIsNone(ice_low_value_reason(row("正常四字", 11, "base")))
        self.assertIsNone(ice_low_value_reason(row("七个字以内正常", 100, "ext")))
        self.assertEqual(
            ice_low_value_reason(row("低频四字", 10, "base")), "rare_base"
        )
        self.assertEqual(
            ice_low_value_reason(row("二〇二六年", 100, "ext")),
            "numeric_template",
        )
        self.assertEqual(
            ice_low_value_reason(row("超过七个字的扩展短语", 100, "ext")),
            "long_ext",
        )
        self.assertEqual(
            ice_low_value_reason(row("这是一个长度超过十一字的完整句子", 999, "base")),
            "overlong",
        )

    def test_ice_slim_profile_keeps_low_frequency_medicine_names(self) -> None:
        medicine_names = (
            "阿莫西林片",
            "奥美拉唑胶囊",
            "苯巴比妥钠注射液",
            "盐酸左氧氟沙星滴眼液",
            "注射用醋酸卡泊芬净",
        )
        for word in medicine_names:
            with self.subTest(word=word):
                row = SourceRow(word, (), 1, "base", 0, 0)
                self.assertTrue(is_likely_medicine_name(word))
                self.assertIsNone(ice_low_value_reason(row))

        self.assertFalse(is_likely_medicine_name("纪录片"))
        self.assertFalse(is_likely_medicine_name("保存图片"))
        self.assertFalse(is_likely_medicine_name("被动扩散"))
        self.assertFalse(is_likely_medicine_name("爆炒肉片"))
        self.assertFalse(is_likely_medicine_name("普通四字词"))

    def test_position_specific_codes_follow_confirmed_fly_key_rules(self) -> None:
        self.assertEqual(
            code_candidates_from_full_codes(("zfu", "qjo", "qlv")),
            ["zqq", "zqqu", "zqquo", "zqquov"],
        )
        self.assertEqual(
            code_candidates_from_full_codes(("hya", "yba", "ero", "fzu")),
            ["hyef", "hyefa", "hyefaa"],
        )
        self.assertEqual(PINYIN_PREFIX_OVERRIDES["zhao"], "fz")
        self.assertEqual(PINYIN_PREFIX_OVERRIDES["zhe"], "fe")

    def test_rime_ice_conversion_deduplicates_with_local_priority(self) -> None:
        sources = {
            "base": source_text(
                "本地词\tben di ci\t100",
                "新词\txin ci\t90",
                "重复词\tchong fu ci\t80",
                "傻逼\tsha bi\t70",
            ),
            "ext": source_text(
                "新词\txin ci\t999",
                "扩展词\tkuo zhan ci\t60",
            ),
            "others": source_text("扩展词\tkuo zhan ci"),
        }
        character_codes = {
            "新": ("xbv",),
            "词": ("cko",),
            "重": ("wyi",),
            "复": ("fju",),
            "扩": ("klv",),
            "展": ("qfv",),
        }
        prefixes = {
            "xin": "xb",
            "ci": "ck",
            "chong": "wy",
            "fu": "fj",
            "kuo": "kl",
            "zhan": "qf",
        }

        rows, stats = build_ice_rows(
            sources,
            character_codes,
            prefixes,
            {"本地词"},
            defaultdict(set),
        )

        self.assertEqual({row.word for row in rows}, {"新词", "重复词", "扩展词"})
        self.assertEqual(stats["deduplicated_local"], 1)
        self.assertEqual(stats["deduplicated_upstream"], 2)
        self.assertEqual(stats["skipped_rejected"], 1)

    def test_common_homophones_get_shorter_codes_first(self) -> None:
        sources = {
            "base": source_text(
                "新词\txin ci\t100",
                "心辞\txin ci\t10",
            ),
            "ext": source_text(),
            "others": source_text(),
        }
        character_codes = {
            "新": ("xbv",),
            "心": ("xbv",),
            "词": ("cko",),
            "辞": ("cko",),
        }
        rows, _ = build_ice_rows(
            sources,
            character_codes,
            {"xin": "xb", "ci": "ck"},
            set(),
            {"local": {"本地词"}},
        )

        codes = {row.word: row.code for row in rows}
        self.assertEqual(codes["新词"], "xbck")
        self.assertEqual(codes["心辞"], "xbckv")

    def test_short_words_take_base_codes_before_long_phrases(self) -> None:
        sources = {
            "base": source_text(
                "甲乙丙丁\tjia yi bing ding\t9999",
                "短语\tduan yu\t1",
            ),
            "ext": source_text(),
            "others": source_text(),
        }
        character_codes = {
            "甲": ("aba",),
            "乙": ("bba",),
            "丙": ("cca",),
            "丁": ("dda",),
            "短": ("aba",),
            "语": ("cda",),
        }
        prefixes = {
            "jia": "ab",
            "yi": "bb",
            "bing": "cc",
            "ding": "dd",
            "duan": "ab",
            "yu": "cd",
        }

        rows, _ = build_ice_rows(
            sources,
            character_codes,
            prefixes,
            set(),
            defaultdict(set),
        )

        codes = {row.word: row.code for row in rows}
        self.assertEqual(codes["短语"], "abcd")
        self.assertEqual(codes["甲乙丙丁"], "abcda")

    def test_collision_pruning_does_not_exceed_local_rate(self) -> None:
        local = {f"l{index}": {f"词{index}"} for index in range(98)}
        local["shared"] = {"甲", "乙"}
        rows = [
            GeneratedRow(f"唯一{index}", f"new{index}", 100, 0, index)
            for index in range(100)
        ]
        rows.extend(
            [
                GeneratedRow("高频", "new0", 90, 0, 100),
                GeneratedRow("低频", "new0", 10, 2, 101),
            ]
        )

        selected, stats = prune_ice_collisions(rows, local)

        self.assertIn("高频", {row.word for row in selected})
        self.assertNotIn("低频", {row.word for row in selected})
        self.assertLessEqual(
            stats["combined_collision_rows"] * stats["local_rows"],
            stats["local_collision_rows"] * stats["combined_rows"],
        )

    def test_collision_budget_prefers_medicine_over_ordinary_long_tail(self) -> None:
        local = {f"l{index}": {f"词{index}"} for index in range(98)}
        local["shared"] = {"甲", "乙"}
        rows = [
            GeneratedRow(f"唯一{index}", f"new{index}", 100, 0, index)
            for index in range(100)
        ]
        rows.extend(
            [
                GeneratedRow("普通长尾", "new0", 100, 0, 100),
                GeneratedRow("阿莫西林片", "new1", 1, 0, 101, True),
            ]
        )

        selected, stats = prune_ice_collisions(rows, local)
        selected_words = {row.word for row in selected}

        self.assertIn("阿莫西林片", selected_words)
        self.assertNotIn("普通长尾", selected_words)
        self.assertLessEqual(
            stats["combined_collision_rows"] * stats["local_rows"],
            stats["local_collision_rows"] * stats["combined_rows"],
        )

    def test_danzi_uses_local_name_and_pinned_source(self) -> None:
        lock = load_lock()
        rendered = render_danzi("不\tb\n宾\tbb\n滨\tbbv\n", lock)

        self.assertIn("name: eosphoros.danzi", rendered)
        self.assertIn(lock["sources"]["rime_jiandao"]["commit"], rendered)
        self.assertTrue(rendered.endswith("不\tb\n宾\tbb\n滨\tbbv\n"))

    def test_english_sources_are_namespaced_normalized_and_deduplicated(self) -> None:
        rows, stats = build_english_rows(
            {
                "en": source_text("Hello\tHello", "C++\tC++", "README.md\tREADME.md"),
                "en_ext": source_text("Hello\tHello", "C#\tC#", "纯符号\t+++", "A4\tA4"),
            },
            {"ia"},
        )

        self.assertEqual(
            rows,
            [
                ("Hello", "ihello"),
                ("C++", "icpp"),
                ("README.md", "ireadmemd"),
                ("C#", "icsharp"),
            ],
        )
        self.assertEqual(stats["english_deduplicated_upstream"], 1)
        self.assertEqual(stats["english_skipped_unreachable"], 1)
        self.assertEqual(stats["english_skipped_local_code_collision"], 1)

    def test_generated_files_match_locked_checksums(self) -> None:
        lock = load_lock()
        self.assertEqual(verify_generated_hashes(ROOT), [])
        self.assertEqual(verify_generated_state(ROOT, lock), [])

        changed_lock = deepcopy(lock)
        changed_lock["sources"]["rime_ice"]["commit"] = "0" * 40
        self.assertEqual(verify_generated_state(ROOT, changed_lock), [])

    def test_ice_dictionary_is_imported_before_specialty_and_long_tail_wordlists(self) -> None:
        text = (ROOT / "eosphoros.full.dict.yaml").read_text(encoding="utf-8")
        self.assertIn("  - dicts/eosphoros/eosphoros.ice", text)
        self.assertLess(
            text.index("  - dicts/eosphoros/eosphoros.ice"),
            text.index("  - dicts/eosphoros/eosphoros.catholicism"),
        )
        self.assertLess(
            text.index("  - dicts/eosphoros/eosphoros.ice"),
            text.index("  - dicts/eosphoros/eosphoros.fjcy"),
        )
        self.assertLess(
            text.index("  - dicts/eosphoros/eosphoros.wanxiang.jichu"),
            text.index("  - dicts/eosphoros/eosphoros.fjcy"),
        )

    def test_wanxiang_dictionaries_are_split_below_dicts_eosphoros_after_ice(self) -> None:
        text = (ROOT / "eosphoros.full.dict.yaml").read_text(encoding="utf-8")
        names = [name for name, _ in RIME_WANXIANG_FILES]
        paths = [
            ROOT / "dicts" / "eosphoros" / f"eosphoros.wanxiang.{name}.dict.yaml"
            for name in names
        ]
        for name, path in zip(names, paths, strict=True):
            table = f"dicts/eosphoros/eosphoros.wanxiang.{name}"
            self.assertIn(f"  - {table}", text)
            self.assertLess(
                text.index("  - dicts/eosphoros/eosphoros.ice"), text.index(f"  - {table}")
            )
            self.assertTrue(path.is_file())
        self.assertFalse((ROOT / "eosphoros.wanxiang.dict.yaml").exists())
        rows = [row for path in paths for row in iter_dictionary_rows(path)]
        self.assertEqual(len(rows), len({word for word, _ in rows}))
        self.assertTrue(all(re.fullmatch(r"[a-z]{3,6}", code) for _, code in rows))
        wanxiang_codes = {code for _, code in rows}
        higher_priority_codes = {
            code
            for path in DICT_DIR.glob("eosphoros.*.dict.yaml")
            if path.name != "eosphoros.en.dict.yaml" and ".wanxiang." not in path.name
            for _, code in iter_dictionary_rows(path)
        }
        self.assertEqual(wanxiang_codes & higher_priority_codes, set())
        lock = load_lock()
        self.assertEqual(lock["sources"]["rime_wanxiang"]["branch"], "wanxiang")
        self.assertEqual(lock["sources"]["rime_wanxiang"]["license"], "CC-BY-4.0")

    def test_english_dictionary_uses_main_schema_i_namespace(self) -> None:
        extended = (ROOT / "eosphoros.full.dict.yaml").read_text(encoding="utf-8")
        schema = (ROOT / "eosphoros.schema.yaml").read_text(encoding="utf-8")
        self.assertIn("  - dicts/eosphoros/eosphoros.en", extended)
        self.assertIn("xform/^i(.+)$/$1/", schema)
        self.assertIn('prefix: "i"', schema)
        self.assertIn("max_code_length: 64", schema)
        self.assertNotIn("- eosphoros.en", schema)
        self.assertFalse((ROOT / "eosphoros.en.schema.yaml").exists())
        rows = list(iter_dictionary_rows(DICT_DIR / "eosphoros.en.dict.yaml"))
        self.assertGreater(len(rows), 20_000)
        self.assertEqual(len(rows), len(set(rows)))
        self.assertTrue(all(re.fullmatch(r"i[a-z]+", code) for _, code in rows))
        english_codes = {code for _, code in rows}
        local_files = (
            "eosphoros.user.dict.yaml",
            "eosphoros.zzc.dict.yaml",
            "eosphoros.danzi.dict.yaml",
            "eosphoros.cizu.dict.yaml",
            "eosphoros.catholicism.dict.yaml",
            "eosphoros.protestantism.dict.yaml",
            "eosphoros.orthodoxy.dict.yaml",
            "eosphoros.oriental.dict.yaml",
            "eosphoros.assyrian.dict.yaml",
            "eosphoros.core.dict.yaml",
            "eosphoros.fjcy.dict.yaml",
            "eosphoros.ice.dict.yaml",
        )
        local_codes = {
            code
            for filename in local_files
            if (DICT_DIR / filename).is_file()
            for _, code in iter_dictionary_rows(DICT_DIR / filename)
        }
        self.assertEqual(english_codes & local_codes, set())

    def test_rime_ice_emoji_overlay_is_loaded_by_the_existing_lua_filter(self) -> None:
        schema = (ROOT / "eosphoros.schema.yaml").read_text(encoding="utf-8")
        chars = (
            ROOT / "opencc" / "eosphoros" / "eosphoros_emoji_extra_chars.lua"
        ).read_text(encoding="utf-8")
        phrases = (
            ROOT / "opencc" / "eosphoros" / "eosphoros_emoji_extra_phrases_0.lua"
        ).read_text(encoding="utf-8")
        lock = load_lock()

        self.assertIn('dataset_name: "eosphoros_emoji_extra"', schema)
        self.assertIn('["嗅"] = "嗅 👃"', chars)
        self.assertIn('["熬夜"] = "熬夜 🫩"', phrases)
        self.assertIn('["指纹"] = "指纹 🫆"', phrases)
        self.assertGreater(lock["statistics"]["emoji_extra_rows"], 2_000)
        self.assertIn("opencc/emoji.txt", lock["sources"]["rime_ice"]["files"])

    def test_release_conversion_includes_ice_dictionary(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "create-release.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("tools/build_yong_table.py", workflow)
        self.assertIn("--profiles-output-dir yong_profiles", workflow)
        self.assertIn('yong_profiles/$profile/eosphoros.txt', workflow)
        self.assertIn('yong_profiles/$profile/dazhu.txt', workflow)
        manifest = (
            ROOT / "packaging/fcitx5/table/production-dictionaries.tsv"
        ).read_text(encoding="utf-8")
        self.assertIn("eosphoros.ice.dict.yaml", manifest)
        self.assertIn("eosphoros.en.dict.yaml", manifest)
        self.assertIn("eosphoros.wanxiang.yaopin.dict.yaml", manifest)
        self.assertIn("eosphoros.wanxiang.jichu.dict.yaml", manifest)

    def test_incremental_updater_compares_pinned_git_commits(self) -> None:
        script = (ROOT / "tools" / "update_upstream_dictionaries.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn('"diff", "--name-only"', script)
        self.assertIn('"--refresh-source"', script)
        self.assertIn("update_versions.py", script)
        self.assertIn("build_fcitx5_themes.py", script)
        self.assertIn("build_mobile_themes.py", script)
        self.assertIn("update_readme_dictionary_stats.py", script)
        self.assertIn("Get-Command python", script)
        self.assertNotIn("D:\\", script)

        version_script = (ROOT / "tools" / "update_versions.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('ROOT / "fcitx5" / "themes.yaml"', version_script)
        self.assertIn(
            'ROOT / "mobile_themes" / "palettes.yaml"', version_script
        )

    def test_scheduled_sync_opens_a_validated_pull_request(self) -> None:
        workflow = (
            ROOT / ".github" / "workflows" / "sync-upstream-dictionaries.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('cron: "17 4 * * 1"', workflow)
        self.assertIn("update_upstream_dictionaries.ps1", workflow)
        self.assertIn("pixi run check", workflow)
        self.assertIn("pixi run lua tests/run.lua", workflow)
        self.assertIn("./tools/publish_automation_pr.ps1", workflow)
        self.assertIn("VERSION", workflow)
        self.assertIn("*.yaml", workflow)
        self.assertEqual(workflow.count("            fcitx5 `"), 1)
        self.assertEqual(workflow.count('"fcitx5"'), 1)
        self.assertEqual(workflow.count("            mobile_themes `"), 1)
        self.assertEqual(workflow.count('"mobile_themes"'), 1)


if __name__ == "__main__":
    unittest.main()
