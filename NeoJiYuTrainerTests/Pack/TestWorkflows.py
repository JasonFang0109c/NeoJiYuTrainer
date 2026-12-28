# SPDX-License-Identifier: MIT
"""校验 nightly 与发布工作流的触发条件、产物与版本号来源。"""

import re
import unittest
from pathlib import Path

WORKFLOW_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def read_workflow(name):
    return (WORKFLOW_DIR / name).read_text(encoding="utf-8")


class OfflineChecksWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checks = read_workflow("Checks.yml")
        cls.build = read_workflow("Build.yml")
        cls.nightly = read_workflow("NightlyBuild.yml")

    def test_checks_cover_test_pushes_and_relevant_pull_requests(self):
        triggers = self.checks.split("  workflow_call:\n", 1)[0]
        push, pull_request = triggers.split("  pull_request:\n", 1)
        test_paths = {"NeoJiYuTrainerTests/**", "NeoJiYuTrainerUITests/**"}
        build_paths = set(re.findall(r'- "([^"]+)"', self.nightly))
        for trigger, paths in (
            (push, test_paths),
            (pull_request, build_paths | test_paths),
        ):
            with self.subTest(paths=paths):
                self.assertIn("branches: [main]", trigger)
                self.assertEqual(set(re.findall(r'- "([^"]+)"', trigger)), paths)
        self.assertIn("permissions:\n  contents: read", self.checks)
        self.assertNotIn("pull_request_target:", self.checks)
        self.assertNotIn("contents: write", self.checks)

    def test_mixed_push_skips_duplicate_checks(self):
        build_paths = set(re.findall(r'- "([^"]+)"', self.nightly))
        shell_paths = self.checks.split("build_paths=(", 1)[1].split(")", 1)[0]
        self.assertEqual(
            set(shell_paths.split()), {path.removesuffix("/**") for path in build_paths}
        )
        self.assertIn(
            'git diff --quiet --no-renames "$BEFORE" "$GITHUB_SHA"', self.checks
        )
        self.assertIn("github.event_name == 'push' && !inputs.for_build", self.checks)
        self.assertIn("needs.changes.outputs.tests_only == 'true'", self.checks)
        self.assertIn("group: offline-", self.checks)
        self.assertIn("group: nightly-build", self.nightly)

    def test_packaging_depends_on_shared_checks(self):
        self.assertIn("uses: ./.github/workflows/Checks.yml", self.build)
        self.assertIn("for_build: true", self.build)
        self.assertIn("    needs: checks\n    name: Build Windows EXE", self.build)
        self.assertNotIn("-m unittest", self.build)
        self.assertNotIn(r"Pack\Build.ps1", self.checks)
        self.assertIn("QT_QPA_PLATFORM: offscreen", self.checks)
        self.assertIn("uv sync --locked --no-dev", self.checks)

    def test_checks_have_separate_steps(self):
        for name in ("Run core tests", "Run UI tests", "Compile Python sources"):
            with self.subTest(step=name):
                self.assertIn(f"- name: {name}\n", self.checks)

    def test_summary_records_checked_commit_and_pr_head(self):
        self.assertIn("git rev-parse HEAD", self.checks)
        self.assertIn("git log -1 --format=%s", self.checks)
        self.assertIn("github.event.pull_request.head.sha", self.checks)
        self.assertIn("GITHUB_STEP_SUMMARY", self.checks)
        self.assertIn("job.status", self.checks)

    def test_checks_propagate_each_command_exit_code(self):
        checks = (
            r"unittest discover -s NeoJiYuTrainerTests -t \. -v\s+if \(\$LASTEXITCODE -ne 0\) \{ exit \$LASTEXITCODE \}",
            r"unittest discover -s NeoJiYuTrainerUITests -t \. -v\s+if \(\$LASTEXITCODE -ne 0\) \{ exit \$LASTEXITCODE \}",
            r"compileall -q NeoJiYuTrainer NeoJiYuTrainerUI NeoJiYuTrainerTests NeoJiYuTrainerUITests\s+if \(\$LASTEXITCODE -ne 0\) \{ exit \$LASTEXITCODE \}",
        )
        for check in checks:
            with self.subTest(check=check):
                self.assertRegex(self.checks, check)


class NightlyWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = read_workflow("NightlyBuild.yml")
        cls.build = read_workflow("Build.yml")

    def test_workflow_has_name_and_triggers(self):
        self.assertIn("name: Nightly Build", self.workflow)
        self.assertIn("push:", self.workflow)
        self.assertIn("- main", self.workflow)
        self.assertIn("workflow_dispatch:", self.workflow)

    def test_workflow_skips_docs_only_changes(self):
        self.assertIn("paths:", self.workflow)
        for pattern in (
            '"NeoJiYuTrainer/**"',
            '"NeoJiYuTrainerHost/**"',
            '"NeoJiYuTrainerHooks/**"',
            '"NeoJiYuTrainerNet/**"',
            '"Pack/**"',
            '"Scripts/**"',
            '"pyproject.toml"',
            '"uv.lock"',
            '".python-version"',
            '".github/workflows/**"',
        ):
            self.assertIn(pattern, self.workflow)
        self.assertNotIn('"assets/**"', self.workflow)
        self.assertNotIn('"packaging/**"', self.workflow)
        self.assertNotIn('"docs/**"', self.workflow)
        self.assertNotIn('"NeoJiYuTrainerTests/**"', self.workflow)
        self.assertNotIn('"NeoJiYuTrainerUITests/**"', self.workflow)
        self.assertNotIn('"**/*.md"', self.workflow)

    def test_workflow_reuses_shared_build_with_nightly_channel(self):
        self.assertIn("uses: ./.github/workflows/Build.yml", self.workflow)
        self.assertIn("channel: nightly", self.workflow)
        self.assertNotIn("Build.ps1", self.workflow)

    def test_shared_build_produces_four_editions(self):
        self.assertIn("runs-on: windows-latest", self.build)
        self.assertIn("Pack\\Build.ps1 -Clean", self.build)
        # 不再按 variants 选择子集：只要工作流触发，就固定构建两种形态的
        # 正常与调试版本共四个产物，再由发布流程一起上传。
        self.assertNotIn("variants:", self.build)
        self.assertNotIn("-Variant", self.build)
        self.assertIn("$targets = @(", self.build)
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            with self.subTest(name=name):
                self.assertIn(f'Name = "{name}"', self.build)
        self.assertEqual(self.build.count('Suffix = "_debug"'), 2)
        self.assertNotIn("NeoJiYuTrainer_Gui", self.build)
        self.assertIn(
            '$fileName = $target.Name + "-v" + $env:VERSION + $target.Suffix + ".exe"',
            self.build,
        )
        self.assertNotIn("_Debug", self.build)
        self.assertIn("name: NeoJiYuTrainer-build", self.build)
        self.assertIn("path: dist/*.exe", self.build)
        self.assertNotIn("NeoJiYuTrainer-Licenses", self.build)
        self.assertNotIn("cli\\main.py", self.build)
        self.assertNotIn("NeoJiYuTrainer-cli", self.build)

    def test_shared_build_keeps_base_version_without_nightly_date_suffix(self):
        self.assertNotIn("ToString('yyyyMMdd')", self.build)
        self.assertNotIn("-nightly.", self.build)
        self.assertIn('$env:INPUT_CHANNEL -eq "nightly"', self.build)
        self.assertIn("$display = $version", self.build)
        self.assertIn('$display = "$version-$commit"', self.build)
        self.assertIn("version=$version", self.build)

    def test_shared_build_appends_commit_hash_to_test_versions(self):
        self.assertNotIn("$base = $version", self.build)
        self.assertIn('$commit = ""', self.build)
        self.assertIn("$commit = $env:GITHUB_SHA.Substring(0, 7)", self.build)
        self.assertIn('$display = "$version-$commit"', self.build)
        self.assertNotIn("base=$base", self.build)
        self.assertIn("commit=$commit", self.build)
        self.assertIn("display=$display", self.build)
        self.assertIn("value: ${{ jobs.build.outputs.display }}", self.build)
        # 构建提交单独作为 build_commit 输出，发布页用它指向同一个提交。
        self.assertIn("value: ${{ jobs.build.outputs.build_commit }}", self.build)
        self.assertIn("build_commit: ${{ github.sha }}", self.build)
        self.assertIn('-Commit "${{ steps.version.outputs.commit }}"', self.build)
        self.assertIn("VERSION: ${{ steps.version.outputs.display }}", self.build)
        self.assertIn('-Version "${{ steps.version.outputs.version }}"', self.build)
        self.assertNotIn("outputs.base", self.build)

    def test_workflow_notes_use_v_prefixed_display_version(self):
        # 标题用基础版本号的 v 前缀，Version 行用带提交哈希的显示版本。
        self.assertIn("VERSION: ${{ needs.build.outputs.version }}", self.workflow)
        self.assertIn("DISPLAY: ${{ needs.build.outputs.display }}", self.workflow)
        self.assertIn("# Nightly Build v${VERSION}", self.workflow)
        self.assertIn("- **Version:** \\`v${DISPLAY}\\`", self.workflow)
        self.assertIn(
            "name: Nightly Build v${{ needs.build.outputs.version }}",
            self.workflow,
        )
        self.assertNotIn(
            "NeoJiYuTrainer-v${{ needs.build.outputs.version }}.exe",
            self.workflow,
        )

    def test_workflow_notes_list_version_build_time_commit_and_run(self):
        # 顺序固定为版本号、构建时间、提交、工作流运行，便于开工单时逐项抄录。
        order = [
            "- **Version:**",
            "- **Built at:**",
            "- **Commit:**",
            "- **Workflow run:**",
        ]
        positions = [self.workflow.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))

    def test_workflow_notes_keep_assets_line_plain(self):
        # 两种形态的正常与调试版本各占一行，说明保持简短且不再重复日志等级。
        for line in (
            "- \\`NeoJiYuTrainer-v${DISPLAY}.exe\\`（完整版）",
            "- \\`NeoJiYuTrainer-v${DISPLAY}_debug.exe\\`（完整版调试版）",
            "- \\`NeoJiYuTrainer_Cli-v${DISPLAY}.exe\\`（纯 CLI 版）",
            "- \\`NeoJiYuTrainer_Cli-v${DISPLAY}_debug.exe\\`（纯 CLI 版调试版）",
        ):
            with self.subTest(line=line):
                self.assertIn(line, self.workflow)
        self.assertNotIn("NeoJiYuTrainer_Gui", self.workflow)
        self.assertNotIn("从 DEBUG 起记录日志", self.workflow)
        self.assertNotIn("正常版本", self.workflow)
        self.assertNotIn("CLI 与 GUI 二合一", self.workflow)
        self.assertNotIn("_Debug", self.workflow)
        self.assertNotIn("- \\`NeoJiYuTrainer.exe\\`", self.workflow)
        self.assertNotIn("图形界面与命令行共用", self.workflow)
        self.assertNotIn("${commit_message}", self.workflow)
        self.assertNotIn("git log -1 --pretty=%B", self.workflow)
        self.assertNotIn("## 更新日志", self.workflow)

    def test_workflow_lists_build_commit_after_checksums(self):
        self.assertIn("## Commits", self.workflow)
        self.assertIn("${commit_list}", self.workflow)
        self.assertGreater(
            self.workflow.index("## Commits"),
            self.workflow.index("## SHA256"),
        )

    def test_shared_build_uses_uv_locked_environment(self):
        self.assertIn("uses: astral-sh/setup-uv@v10.4.2", self.build)
        self.assertIn('version: "0.14.0"', self.build)
        self.assertIn('python-version: "3.14.10"', self.build)
        self.assertIn('cache-dependency-glob: "uv.lock"', self.build)
        self.assertIn("uv sync --locked --no-dev", self.build)
        self.assertNotIn("actions/setup-python", self.build)
        self.assertNotIn("pip install", self.build)
        self.assertNotIn("python -m venv", self.build)
        self.assertNotIn("requirements.txt", self.build)

    def test_workflow_links_each_commit(self):
        # 提交行把缩写哈希链到 commit 页面，方便从发布说明直接看改动。
        self.assertIn("/commit/%H", self.workflow)
        self.assertIn("git log -1 --pretty=format:", self.workflow)
        self.assertNotIn("--pretty=format:'- `%h` %s'", self.workflow)

    def test_workflow_records_single_build_commit(self):
        self.assertNotIn("Select build commit", self.build)
        self.assertNotIn("git checkout", self.build)
        self.assertIn("build_commit: ${{ github.sha }}", self.build)
        self.assertIn(
            "target_commitish: ${{ needs.build.outputs.build_commit }}", self.workflow
        )

    def test_workflow_publishes_four_editions(self):
        self.assertIn("files: |", self.workflow)
        files_block = self.workflow.split("files: |", 1)[1]
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            for suffix in ("", "_debug"):
                expected = (
                    f"dist/{name}-v${{{{ needs.build.outputs.display }}}}{suffix}.exe"
                )
                with self.subTest(name=name, suffix=suffix):
                    self.assertIn(expected, files_block)
        self.assertNotIn("NeoJiYuTrainer_Gui", self.workflow)
        self.assertNotIn("dist/NeoJiYuTrainer.exe", files_block)
        self.assertNotIn("_Debug", files_block)
        self.assertNotIn("variants: both", self.workflow)
        for label in (
            "EXE:",
            "EXE (Debug):",
            "CLI:",
            "CLI (Debug):",
        ):
            with self.subTest(label=label):
                self.assertIn(label, self.workflow)
        self.assertNotIn("GUI:", self.workflow)

    def test_workflow_links_corresponding_source(self):
        self.assertNotIn("NeoJiYuTrainer-Licenses", self.workflow)
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            self.assertIn(f"{name}-v${{DISPLAY}}.exe --licenses", self.workflow)
        self.assertIn("PySideSix-Frameless-Window", self.workflow)
        self.assertIn("/archive/${BUILD_COMMIT}.zip", self.workflow)
        self.assertIn(
            "/blob/${BUILD_COMMIT}/Pack/Packaging/Licenses/Sources.md", self.workflow
        )

    def test_workflow_reuses_same_day_release_and_deletes_on_new_day(self):
        # 同一天只在原预发布上更新资产与说明，跨天才删除重建：
        # 每次删除重建都会推一条 release 事件，关注者的动态会被刷屏。
        self.assertIn("Decide whether to reuse today's nightly release", self.workflow)
        self.assertIn('echo "reuse=true" >> "${GITHUB_OUTPUT}"', self.workflow)
        self.assertIn('echo "reuse=false" >> "${GITHUB_OUTPUT}"', self.workflow)
        state = self.workflow.index("Decide whether to reuse today's nightly release")
        self.assertLess(state, self.workflow.index("Remove previous nightly release"))
        self.assertLess(
            self.workflow.index("Remove previous nightly release"),
            self.workflow.index("Publish Nightly Build pre-release"),
        )

    def test_workflow_skips_removal_when_today_release_exists(self):
        # 删除步骤只在新的一天执行，同一天走 overwrite_files 原地替换。
        self.assertIn(
            "if: ${{ steps.nightly_state.outputs.reuse != 'true' }}",
            self.workflow,
        )
        self.assertIn("gh release delete nightly --yes --cleanup-tag", self.workflow)
        self.assertIn("overwrite_files: true", self.workflow)

    def test_workflow_clears_stale_assets_before_reusing(self):
        # 资产名带提交哈希，复用当天预发布时旧名字的资产不会被覆盖，
        # 发布后统一清理，只保留本次构建的 EXE。
        self.assertIn("name: Prune unexpected nightly assets", self.workflow)
        self.assertIn("expected_names=(", self.workflow)
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            for suffix in ("", "_debug"):
                with self.subTest(name=name, suffix=suffix):
                    self.assertIn(f'"{name}-v${{DISPLAY}}{suffix}.exe"', self.workflow)
        self.assertNotIn("NeoJiYuTrainer_Gui", self.workflow)
        self.assertNotIn("_Debug", self.workflow)
        self.assertIn(
            "gh release view nightly --json assets --jq '.assets[].name'",
            self.workflow,
        )
        self.assertIn("gh release delete-asset nightly", self.workflow)
        self.assertIn('if [[ "${keep}" != "true" ]]; then', self.workflow)
        self.assertGreater(
            self.workflow.index("Prune unexpected nightly assets"),
            self.workflow.index("Publish Nightly Build pre-release"),
        )

    def test_workflow_compares_release_creation_date_in_utc(self):
        # 发布标题不再带日期，按现有预发布在 GitHub 的 UTC 创建日期判断是否同日复用。
        self.assertIn("today=\"$(date -u '+%Y-%m-%d')\"", self.workflow)
        self.assertIn(
            "created=\"$(gh release view nightly --json createdAt --jq '.createdAt')\"",
            self.workflow,
        )
        self.assertIn('if [[ "${created:0:10}" == "${today}" ]]; then', self.workflow)
        self.assertIn("gh release view nightly --json name", self.workflow)
        self.assertNotIn('stamp="${VERSION##*-nightly.}"', self.workflow)

    def test_workflow_moves_nightly_tag_only_when_reusing(self):
        # 复用当天的预发布时是原地更新，标签要挪到本次提交。
        self.assertIn("Point nightly tag at this build", self.workflow)
        self.assertIn(
            "if: ${{ steps.nightly_state.outputs.reuse == 'true' }}",
            self.workflow,
        )
        self.assertIn(
            '"repos/${GITHUB_REPOSITORY}/git/refs/tags/nightly"', self.workflow
        )
        self.assertGreater(
            self.workflow.index("Point nightly tag at this build"),
            self.workflow.index("Publish Nightly Build pre-release"),
        )

    def test_workflow_replaces_prerelease_with_nightly_tag(self):
        self.assertIn("tag_name: nightly", self.workflow)
        self.assertIn("prerelease: true", self.workflow)
        self.assertIn("make_latest: false", self.workflow)


class ReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = read_workflow("Release.yml")

    def test_release_is_manual_only(self):
        self.assertIn("name: Release", self.workflow)
        self.assertIn("workflow_dispatch:", self.workflow)
        self.assertNotIn("push:", self.workflow)
        self.assertNotIn("schedule:", self.workflow)

    def test_release_builds_stable_channel_and_reuses_shared_build(self):
        self.assertIn("uses: ./.github/workflows/Build.yml", self.workflow)
        self.assertIn("channel: stable", self.workflow)
        self.assertNotIn("inputs.version", self.workflow)

    def test_release_has_no_version_override_input(self):
        # 正式版版本号只来自 Version.py；保留输入再校验会与其矛盾。
        self.assertNotIn("description: 版本号", self.workflow)
        self.assertNotIn("version: ${{ inputs.version }}", self.workflow)

    def test_release_guards_against_version_mismatch_and_existing_tag(self):
        self.assertIn("grep -oP '__version__\\s*=\\s*\"\\K[^\"]+'", self.workflow)
        self.assertIn(
            'git rev-parse -q --verify "refs/tags/v${version}"', self.workflow
        )
        self.assertIn("NeoJiYuTrainer/Shared/Version.py", self.workflow)
        self.assertNotIn("NeoJiYuTrainerHost/core/constants.py", self.workflow)
        self.assertIn("正式版版本号不能带预发布后缀", self.workflow)

    def test_release_uses_lowercase_dev_null(self):
        # Ubuntu runner 区分大小写，/Dev/null 不存在会让重定向失败，
        # 标签校验与 previous_tag 取值都会被静默跳过。
        self.assertIn("/dev/null", self.workflow)
        self.assertNotIn("/Dev/", self.workflow)

    def test_release_creates_semver_tag_and_marks_latest(self):
        self.assertIn("tag_name: v${{ needs.build.outputs.version }}", self.workflow)
        self.assertIn("prerelease: false", self.workflow)
        self.assertIn("make_latest: true", self.workflow)
        self.assertIn("overwrite_files: false", self.workflow)
        self.assertIn("draft: ${{ inputs.draft }}", self.workflow)

    def test_release_notes_list_changes_since_previous_tag(self):
        self.assertIn("git describe --tags --abbrev=0 --match 'v*'", self.workflow)
        self.assertIn("## Changes", self.workflow)
        self.assertIn("## SHA256", self.workflow)

    def test_release_publishes_four_editions(self):
        self.assertIn(
            "for base in NeoJiYuTrainer NeoJiYuTrainer_Cli; do",
            self.workflow,
        )
        self.assertNotIn("NeoJiYuTrainer_Gui", self.workflow)
        self.assertIn(
            'cp "dist/${base}-v${version}.exe" "dist/${base}.exe"', self.workflow
        )
        self.assertIn(
            'cp "dist/${base}-v${version}_debug.exe" "dist/${base}_debug.exe"',
            self.workflow,
        )
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            for suffix in ("", "_debug"):
                with self.subTest(name=name, suffix=suffix):
                    self.assertIn(f"dist/{name}{suffix}.exe", self.workflow)
                    self.assertIn(
                        f"dist/{name}-v${{{{ needs.build.outputs.version }}}}{suffix}.exe",
                        self.workflow,
                    )
        self.assertIn("EXE:", self.workflow)
        self.assertIn("CLI:", self.workflow)
        self.assertNotIn("GUI:", self.workflow)
        self.assertNotIn("NeoJiYuTrainer-cli", self.workflow)
        self.assertNotIn("_Debug", self.workflow)

    def test_release_notes_use_concise_asset_descriptions(self):
        self.assertIn("- **Version:** \\`v${version}\\`", self.workflow)
        for line in (
            "- \\`NeoJiYuTrainer.exe\\`（完整版）",
            "- \\`NeoJiYuTrainer_debug.exe\\`（完整版调试版）",
            "- \\`NeoJiYuTrainer_Cli.exe\\`（纯 CLI 版）",
            "- \\`NeoJiYuTrainer_Cli_debug.exe\\`（纯 CLI 版调试版）",
        ):
            with self.subTest(line=line):
                self.assertIn(line, self.workflow)
        self.assertNotIn("NeoJiYuTrainer_Gui", self.workflow)
        self.assertNotIn("从 DEBUG 起记录日志", self.workflow)
        self.assertNotIn("正常版本", self.workflow)
        self.assertNotIn("CLI 与 GUI 二合一", self.workflow)

    def test_stable_release_links_corresponding_source(self):
        self.assertNotIn("NeoJiYuTrainer-Licenses", self.workflow)
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            self.assertIn(f"{name}.exe --licenses", self.workflow)
        self.assertIn("PySideSix-Frameless-Window", self.workflow)
        self.assertIn("/archive/${GITHUB_SHA}.zip", self.workflow)
        self.assertIn(
            "/blob/${GITHUB_SHA}/Pack/Packaging/Licenses/Sources.md", self.workflow
        )


class WorkflowVersionSourceTests(unittest.TestCase):
    def test_workflows_read_version_from_package(self):
        build = read_workflow("Build.yml")
        release = read_workflow("Release.yml")
        self.assertIn("import NeoJiYuTrainer; print(NeoJiYuTrainer.__version__)", build)
        self.assertIsNone(re.search(r'__version__\s*=\s*"', build))
        self.assertNotIn("INPUT_VERSION", build)
        self.assertNotIn("inputs.version", build)
        self.assertNotIn("inputs.version", release)


if __name__ == "__main__":
    unittest.main()
