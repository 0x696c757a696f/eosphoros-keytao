from __future__ import annotations

import re
import unicodedata
import unittest
from pathlib import Path

from tools import clean_dictionary_quality as quality
from tools.audit_long_dictionary_entries import audit, suspicious_reason
from tools.eosphoros_codes import iter_dictionary_rows


ROOT = Path(__file__).resolve().parents[1]


class DictionaryQualityTests(unittest.TestCase):
    def test_declared_replacements_follow_dictionary_rules(self) -> None:
        quality.validate_replacements(ROOT)

    def test_repairs_corruption_and_removes_abusive_rows(self) -> None:
        source = (
            "---\n...\n"
            "淡啦\ttflsa.碳蜡\ttflsv\n"
            "不成其为\tbjqwvvv\n"
            "傻逼\tesbk\n"
            "阴道炎\tydy\n"
        )

        cleaned, replacements, removals = quality.clean_text(
            Path("eosphoros.cizu.dict.yaml"), source
        )

        self.assertIn("淡啦\tdflsa\n碳蜡\ttflsv", cleaned)
        self.assertIn("不成其为\tbjqwvv", cleaned)
        self.assertNotIn("傻逼", cleaned)
        self.assertIn("阴道炎\tydy", cleaned)
        self.assertEqual(replacements, 2)
        self.assertEqual(removals, 1)

    def test_preserves_valid_place_and_sensitive_technical_terms(self) -> None:
        self.assertFalse(quality.is_rejected("密支那", "mfns"))
        self.assertFalse(quality.is_rejected("强奸罪", "qjz"))
        self.assertFalse(quality.is_rejected("阴道炎", "ydy"))
        self.assertTrue(quality.is_rejected("支那人", "fnr"))
        self.assertTrue(quality.is_rejected("肏鬼", "czg"))
        self.assertTrue(quality.is_rejected("调解优先促社会稳定和谐", "tjyxou"))
        self.assertFalse(quality.is_rejected("盐酸左氧氟沙星氯化钠注射液", "yszyvv"))

    def test_removes_sentences_and_reading_notes_but_keeps_fixed_long_terms(self) -> None:
        source = (
            "---\n...\n"
            "你拨打的电话暂时无人接听\tnbdt\n"
            "床前明月光，疑是地上霜。举头望明月，低头思故乡。\tjysv\n"
            "铜臭xiù味(txwi)\ttwwi\n"
            "京都念慈庵蜜炼川贝枇杷膏\tjdng\n"
            "中国共产主义青年团中央委员会\tfgghi\n"
            "元江哈尼族彝族傣族自治县\tyjhxva\n"
        )

        cleaned, _, removals = quality.clean_text(
            Path("eosphoros.cizu.dict.yaml"), source
        )

        self.assertNotIn("你拨打的电话暂时无人接听", cleaned)
        self.assertNotIn("床前明月光", cleaned)
        self.assertNotIn("铜臭xiù味", cleaned)
        self.assertIn("京都念慈庵蜜炼川贝枇杷膏", cleaned)
        self.assertIn("中国共产主义青年团中央委员会", cleaned)
        self.assertIn("元江哈尼族彝族傣族自治县", cleaned)
        self.assertEqual(removals, 3)

    def test_danzi_is_outside_cleanup_scope(self) -> None:
        self.assertNotIn("eosphoros.danzi.dict.yaml", quality.TARGET_NAMES)
        self.assertNotIn("eosphoros.danzi.dict.yaml", quality.ROW_REPLACEMENTS)
        self.assertNotIn("eosphoros.danzi.dict.yaml", quality.ROW_REMOVALS)

    def test_repository_is_already_clean(self) -> None:
        remaining = [result.path.name for result in quality.process(ROOT) if result.changed]
        self.assertEqual(remaining, [])

    def test_maintained_dictionaries_keep_a_strict_row_format(self) -> None:
        maintained = (
            "cizu",
            "fjcy",
            "core",
            "catholicism",
            "protestantism",
            "orthodoxy",
            "oriental",
            "assyrian",
            "bible",
        )
        code_pattern = re.compile(r"[a-z;]+")
        invalid_categories = {"Cc", "Cf", "Cn", "Co", "Cs"}
        problems: list[str] = []
        for name in maintained:
            path = ROOT / "dicts" / "eosphoros" / f"eosphoros.{name}.dict.yaml"
            lines = path.read_text(encoding="utf-8").split("\n")
            for number, line in enumerate(lines[lines.index("...") + 1 :], lines.index("...") + 2):
                if not line or line.startswith("#"):
                    continue
                columns = line.split("\t")
                if len(columns) != 2:
                    problems.append(f"{path.name}:{number}: expected word<TAB>code")
                    continue
                word, code = columns
                if not code_pattern.fullmatch(code):
                    problems.append(f"{path.name}:{number}: code {code!r}")
                if word != word.strip() or not word:
                    problems.append(f"{path.name}:{number}: padded word")
                if unicodedata.normalize("NFC", word) != word:
                    problems.append(f"{path.name}:{number}: word is not NFC")
                if any(unicodedata.category(char) in invalid_categories for char in word):
                    problems.append(f"{path.name}:{number}: invisible or private-use character")
        self.assertEqual(problems[:20], [])

    def test_main_dictionary_has_no_exact_cross_file_duplicates(self) -> None:
        seen: set[tuple[str, str]] = set()
        duplicates: list[tuple[str, str]] = []
        for line in (ROOT / "eosphoros.full.dict.yaml").read_text(
            encoding="utf-8"
        ).splitlines():
            import_name = line.strip().removeprefix("- ")
            if not import_name.startswith("dicts/eosphoros/"):
                continue
            path = ROOT / f"{import_name}.dict.yaml"
            for row in iter_dictionary_rows(path):
                if row in seen:
                    duplicates.append(row)
                seen.add(row)
        self.assertEqual(duplicates, [])

    def test_global_long_entry_audit_protects_terms_and_flags_sentences(self) -> None:
        self.assertIsNone(
            suspicious_reason(
                "eosphoros.yaopin.dict.yaml",
                "盐酸左氧氟沙星氯化钠注射液",
                "yszyvv",
            )
        )
        self.assertIsNone(
            suspicious_reason(
                "eosphoros.cizu.dict.yaml",
                "元江哈尼族彝族傣族自治县",
                "yjhxva",
            )
        )
        self.assertEqual(
            suspicious_reason(
                "eosphoros.cizu.dict.yaml",
                "床前明月光，疑是地上霜。举头望明月，低头思故乡。",
                "jysv",
            ),
            "local_nonlexical_row",
        )

    def test_repository_has_no_unreviewed_long_entry_findings(self) -> None:
        findings, long_rows = audit(ROOT)
        self.assertGreater(long_rows, 0)
        self.assertEqual(findings, [])


if __name__ == "__main__":
    unittest.main()
