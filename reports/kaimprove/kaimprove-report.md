# Kaivor Improvement Engine Audit

- Engine: `FP035.1`
- Generated: `2026-10-24T21:00:01.613312+00:00`
- Scope: active project; historical projects and generated folders excluded
- Files scanned: 337
- Python files checked: 236
- Findings: 63

## Findings by severity

| Severity | Count |
|---|---:|
| Critical | 0 |
| High | 1 |
| Medium | 2 |
| Low | 60 |
| Info | 0 |

## Prioritized findings

## Findings

- **HIGH `SEC002`** `config/news_secrets.json` — Token-shaped value detected; value withheld. Verify whether it is a real credential and rotate it if exposed.
- **MEDIUM `CODE003`** `-n 1,240p news_refresh_runner.py` — Unusual Python filename; excluded from syntax and compile checks for safety. Review manually.
- **MEDIUM `CODE003`** `her_access.py` — Terminal help text from the `less` pager appears at the start of a .py file; excluded from Python syntax and compile checks. File left untouched. Review manually.
- **LOW `CODE001`** `ai/memory.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `ai/planner.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `core/ai/providers.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `core/briefing.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `core/memory/search.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `core/memory/storage.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `core/plugins.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `memory/database.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `memory/models.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `memory/storage.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `scripts/backup.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `scripts/doctor.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `scripts/new_module.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `test.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `tests/test_config.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `tests/test_database.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `tests/test_feeds.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `tests/test_search.py` — Empty Python file; confirm it is intentional.
- **LOW `CODE001`** `update.py` — Empty Python file; confirm it is intentional.
- **LOW `FILE001`** `ai/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `ai/memory.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `ai/planner.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `app/templates/index.html` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `commands/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `config/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/ai/providers.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/briefing.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/database/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/integrations/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/memory/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/memory/search.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/memory/storage.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/plugins.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/providers/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/security/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `core/services/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `database/cache.json` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `database/history.json` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `docs/AI.md` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `docs/API.md` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `docs/Architecture.md` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `docs/Development.md` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `memory/__init__.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `memory/database.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `memory/models.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `memory/storage.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `py_compile` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `scripts/backup.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `scripts/doctor.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `scripts/new_module.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `test.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `tests/test_config.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `tests/test_database.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `tests/test_feeds.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `tests/test_search.py` — Empty file; confirm it is intentional.
- **LOW `FILE001`** `update.py` — Empty file; confirm it is intentional.
- **LOW `SEC001`** `tests/test_kaimprove_fp033.py` — Possible hard-coded credential pattern: assignment for api_key detected; value withheld. Classified as likely test-fixture data; confirm it is synthetic.
- **LOW `SEC001`** `tests/test_kaimprove_fp035.py` — Possible hard-coded credential pattern: assignment for api_key detected; value withheld. Classified as likely test-fixture data; confirm it is synthetic.
- **LOW `SEC001`** `tests/test_kaimprove_fp035.py` — Possible hard-coded credential pattern: assignment for secret detected; value withheld. Classified as likely test-fixture data; confirm it is synthetic.
- **LOW `SEC002`** `tests/test_kaimprove_fp033.py` — Token-shaped value detected; value withheld. Likely test-fixture data; confirm it is synthetic.

## Quality checks

### PASS — Root test suite
- Scope: tests/ only; excludes nested projects and archives
- Command: `/data/data/com.termux/files/usr/bin/python -m pytest -q tests`
- Return code: `0`; duration: 1.249s

```text
........................................................................ [ 51%]
....................................................................     [100%]
140 passed in 0.73s
```

### PASS — Python compilation
- Scope: 236 active Python files; archives and suspicious filenames excluded
- Command: `/data/data/com.termux/files/usr/bin/python -m py_compile add_quick_button.py add_rss_clean.py article_extractor.py brief_quality_validation.py confidence_aware_ai.py evidence_engine.py fix_backend_markdown_strip.py fix_feeds_global.py fix_js_url_clean.py fix_json_error_handling.py fix_network_robustness.py fix_regex_url.py fix_takeaways_selector.py fix_url_cleaning.py importance_engine.py install.py kaivor.py main.py news_feed_quality.py news_freshness.py news_quality.py news_refresh_runner.py news_store.py personal_relevance.py publisher_access.py run.py story_intelligence.py story_timeline.py test.py test_news_freshness.py update.py ai/__init__.py ai/brain.py ai/exceptions.py ai/memory.py ai/models.py ai/planner.py ai/prompts.py ai/providers.py ai/response.py ai/summariser.py app/main.py commands/__init__.py commands/ai.py commands/analytics.py commands/benchmark.py commands/capabilities.py commands/doctor.py commands/models.py commands/providers.py commands/recommend.py commands/routing.py commands/search.py commands/status.py commands/system.py commands/test.py commands/wallet.py config/__init__.py config/config.py config/feeds.py config/local_config.py config/secrets.py config/settings.py config/version.py config/sources/ai.py config/sources/android.py config/sources/football.py config/sources/investment.py config/sources/music.py config/sources/technology.py config/sources/uk.py config/sources/world.py core/app.py core/article.py core/banner.py core/briefing.py core/command_registry.py core/config.py core/dependency_checker.py core/diagnostics.py core/display.py core/logger.py core/menu.py core/news_engine.py core/plugins.py core/system_info.py core/version.py core/ai/__init__.py core/ai/base.py core/ai/conversation.py core/ai/engine.py core/ai/executor.py core/ai/http_client.py core/ai/model_registry.py core/ai/models.py core/ai/prompt_builder.py core/ai/prompts.py core/ai/provider_stats.py core/ai/providers.py core/ai/registry.py core/ai/request.py core/ai/resource_manager.py core/ai/router.py core/ai/scoring.py core/ai/settings.py core/ai/stream.py core/ai/tasks.py core/ai/usage.py core/ai/wallet.py core/commands/base_command.py core/commands/clear_command.py core/commands/exit_command.py core/commands/help_command.py core/commands/search_command.py core/commands/workspace_command.py core/database/__init__.py core/integrations/__init__.py core/knowledge/__init__.py core/knowledge/context_builder.py core/knowledge/document.py core/knowledge/document_loader.py core/knowledge/docx_reader.py core/knowledge/pdf_reader.py core/knowledge/rag_service.py core/knowledge/retrieval_service.py core/knowledge/retriever.py core/knowledge/store.py core/memory/__init__.py core/memory/api.py core/memory/database.py core/memory/manager.py core/memory/models.py core/memory/search.py core/memory/storage.py core/providers/__init__.py core/providers/anthropic.py core/providers/base.py core/providers/deepseek.py core/providers/discovery.py core/providers/google.py core/providers/manager.py core/providers/ollama.py core/providers/openai.py core/providers/openrouter.py core/security/__init__.py core/services/__init__.py database/search.py database/stats.py database/storage.py feeds/feed_manager.py feeds/rss.py feeds/rss_old.py fp034_build/scripts/kaimprove.py fp034_build/tests/test_kaimprove_fp034.py memory/__init__.py memory/database.py memory/models.py memory/storage.py modules/ai_daily_brief.py modules/ai_news.py modules/android.py modules/dashboard.py modules/developer_tools.py modules/diagnostics.py modules/football.py modules/investment.py modules/markets.py modules/music.py modules/news_category.py modules/search.py modules/technology.py modules/uk_news.py modules/weather.py modules/world_news.py modules/developer/__init__.py modules/developer/backup.py modules/developer/cleanup.py modules/developer/dashboard.py modules/developer/git_tools.py modules/developer/logs.py modules/developer/maintenance.py modules/developer/memory_console.py modules/developer/menu.py modules/developer/release_tools.py modules/developer/restore.py modules/developer/statistics.py modules/developer/time_utils.py modules/developer/ui.py modules/developer/verification.py scripts/backup.py scripts/doctor.py scripts/kaimprove.py scripts/new_module.py scripts/release.py tests/run_all.py tests/test_ai.py tests/test_ai_brief_article_retrieval_fp026.py tests/test_ai_brief_retrieval_quality_fp028.py tests/test_ai_brief_validation_fp031.py tests/test_article_extractor_fp026.py tests/test_article_provider.py tests/test_article_provider_route.py tests/test_article_retrieval_diagnostics_fp027.py tests/test_article_retrieval_quality_fp028.py tests/test_brief_evidence_anchoring_fp032.py tests/test_brief_quality_validation_fp030.py tests/test_confidence_aware_ai.py tests/test_config.py tests/test_database.py tests/test_evidence_clarity.py tests/test_evidence_engine.py tests/test_evidence_grounded_ai_fp029.py tests/test_feeds.py tests/test_finance_fp0182.py tests/test_importance_engine.py tests/test_intelligence_quality.py tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py tests/test_kaimprove_fp035.py tests/test_manual_text_brief_ui.py tests/test_news_feed_quality_fp021.py tests/test_news_freshness.py tests/test_news_quality.py tests/test_news_refresh_fp0187.py tests/test_news_refresh_fp019.py tests/test_news_refresh_fp020.py tests/test_news_refresh_isolation.py tests/test_news_reliability_fp022.py tests/test_newsdata.py tests/test_personal_relevance.py tests/test_publisher_access_fp023.py tests/test_publisher_feed_diagnostics_fp025.py tests/test_publisher_feeds_fp024.py tests/test_search.py tests/test_story_intelligence.py tests/test_story_timeline.py`
- Return code: `0`; duration: 0.299s


## Working tree

Changed paths reported by Git: 95

- ` M Kaivor/.gitignore`
- ` M Kaivor/config/__init__.py`
- ` M Kaivor/main.py`
- ` M Kaivor/templates/index.html`
- ` M README_INSTALL.txt`
- `?? "-n 1,240p news_refresh_runner.py"`
- `?? CHANGELOG_FP033.txt`
- `?? CHANGELOG_FP034.txt`
- `?? CHANGELOG_FP034_FIX3.txt`
- `?? CHANGELOG_FP034_HARDENING.txt`
- `?? CHANGELOG_FP035.txt`
- `?? CHANGELOG_FP035_1.txt`
- `?? Kaivor/README_INSTALL_FP010_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP011_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP012_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP013_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP014_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP015_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP016_NEWS.txt`
- `?? Kaivor/README_INSTALL_FP017_NEWS.txt`
- `?? Kaivor/config/news_relevance_profile.json`
- `?? Kaivor/config/secrets.py`
- `?? Kaivor/data/news_saved.json`
- `?? Kaivor/evidence_engine.py`
- `?? Kaivor/importance_engine.py`
- `?? Kaivor/main.py.FP009.backup`
- `?? Kaivor/news_store.py`
- `?? Kaivor/personal_relevance.py`
- `?? Kaivor/story_intelligence.py`
- `?? Kaivor/story_timeline.py`
