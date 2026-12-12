from pathlib import Path
import re
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _contrast_ratio(foreground, background):
    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


class EduBridgeFrontendThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.theme_css = (PROJECT_ROOT / "static/css/themes.css").read_text()
        cls.controls = (PROJECT_ROOT / "templates/partials/theme_control.html").read_text()

    def test_three_theme_choices_are_available_in_the_shared_control(self):
        for value in ("light", "dark", "system"):
            with self.subTest(theme=value):
                self.assertIn(f'value="{value}"', self.controls)
        self.assertEqual(re.findall(r'<option value="([^"]+)"', self.controls), ["light", "dark", "system"])
        for retired_label in ("Warm Sand", "Forest Green", "Neon Dark", "Neon Light"):
            self.assertNotIn(retired_label, self.controls)

    def test_theme_controls_are_available_in_each_portal_and_auth_flow(self):
        templates = (
            "templates/settings.html",
            "templates/landing.html",
            "templates/auth_base.html",
            "templates/admin/base_admin.html",
        )
        for name in templates:
            with self.subTest(template=name):
                self.assertIn("partials/theme_control.html", (PROJECT_ROOT / name).read_text())

    def test_authenticated_student_shell_has_a_theme_control_on_every_page(self):
        source = (PROJECT_ROOT / "templates/base.html").read_text()
        self.assertIn("theme_control_id='student-theme'", source)
        self.assertIn("theme_control_sidebar=true", source)
        for name in (
            "dashboard.html", "profile.html", "scholarships.html", "scholarship_detail.html",
            "eligibility.html", "saved.html", "tracker.html", "assistant.html", "settings.html",
        ):
            template = (PROJECT_ROOT / "templates" / name).read_text()
            with self.subTest(template=name):
                self.assertIn('{% extends "base.html" %}', template)

    def test_landing_and_all_auth_pages_inherit_the_theming_shell(self):
        self.assertIn('{% extends "base.html" %}', (PROJECT_ROOT / "templates/landing.html").read_text())
        self.assertIn('{% extends "base.html" %}', (PROJECT_ROOT / "templates/auth_base.html").read_text())
        for name in ("login.html", "register.html", "forgot_password.html", "verify_email.html", "resend_verification.html", "reset_password.html", "auth_message.html"):
            source = (PROJECT_ROOT / "templates" / name).read_text()
            with self.subTest(template=name):
                self.assertIn('{% extends "auth_base.html" %}', source)

    def test_student_base_loads_controller_before_styles_and_sets_theme_attributes(self):
        base = (PROJECT_ROOT / "templates/base.html").read_text()
        script_index = base.index("js/theme.js")
        base_css_index = base.index("css/style.css")
        theme_css_index = base.index("css/themes.css")
        self.assertLess(script_index, base_css_index)
        self.assertLess(base_css_index, theme_css_index)
        script = (PROJECT_ROOT / "static/js/theme.js").read_text()
        self.assertIn("root.dataset.themeChoice = selected", script)
        self.assertIn("root.dataset.theme = resolved", script)
        self.assertIn('localStorage.setItem(storageKey, selected)', script)
        for value in ("light", "dark", "system"):
            with self.subTest(theme=value):
                self.assertIn(f'"{value}"', script)
        for legacy_pair in ('"sand", "light"', '"forest", "light"', '"neon-light", "light"', '"neon-dark", "dark"'):
            self.assertIn(legacy_pair, script)

    def test_student_page_components_have_theme_token_mappings(self):
        selectors = (
            ".welcome-banner", ".metric-card", ".profile-form-card", ".explorer-filter-panel",
            ".scholarship-card", ".result-card", ".saved-card", ".tracker-card",
            ".assistant-composer", ".auth-card", ".settings-card", ".flash",
        )
        for selector in selectors:
            with self.subTest(selector=selector):
                self.assertIn(selector, self.theme_css)

    def test_each_application_shell_loads_the_shared_theme_assets(self):
        templates = ("templates/base.html", "templates/admin/base_admin.html")
        for name in templates:
            source = (PROJECT_ROOT / name).read_text()
            with self.subTest(template=name):
                self.assertIn("js/theme.js", source)
                self.assertIn("css/themes.css", source)
                self.assertIn("css/accessibility.css", source)

    def test_mazer_assets_are_limited_to_the_student_dashboard_pilot(self):
        base = (PROJECT_ROOT / "templates/base.html").read_text()
        dashboard = (PROJECT_ROOT / "templates/dashboard.html").read_text()
        app_css = (PROJECT_ROOT / "static/vendor/mazer/assets/compiled/css/app.css").read_text()
        dark_css = (PROJECT_ROOT / "static/vendor/mazer/assets/compiled/css/app-dark.css").read_text()
        license_text = (PROJECT_ROOT / "static/vendor/mazer/LICENSE").read_text()

        self.assertIn("{% block page_vendor_styles %}{% endblock %}", base)
        self.assertIn("{% block page_styles %}{% endblock %}", base)
        self.assertIn("vendor/mazer/assets/compiled/css/app.css", dashboard)
        self.assertIn("vendor/mazer/assets/compiled/css/app-dark.css", dashboard)
        self.assertIn("css/mazer-dashboard.css", dashboard)
        self.assertIn("{% block body_class %}student-dashboard-pilot{% endblock %}", dashboard)
        self.assertIn("class=\"metric-card metric-cyan card shadow-sm\"", dashboard)
        self.assertIn("surface-card workflow-panel card", dashboard)
        self.assertNotIn("vendor/mazer", base)
        self.assertNotIn("mazer/assets/compiled/js", dashboard)
        self.assertIn("MIT License", license_text)
        self.assertIn("bootstrap-icons.woff2", app_css)
        font_dir = PROJECT_ROOT / "static/vendor/mazer/assets/compiled/fonts"
        self.assertTrue((font_dir / "bootstrap-icons.woff2").is_file())

    def test_theme_and_portal_styles_keep_mobile_and_tablet_breakpoints(self):
        theme_css = self.theme_css
        student_css = (PROJECT_ROOT / "static/css/style.css").read_text()
        admin_css = (PROJECT_ROOT / "static/css/admin.css").read_text()
        for source, markers in (
            (theme_css, ("max-width: 820px", "max-width: 620px")),
            (student_css, ("max-width: 820px", "max-width: 620px")),
            (admin_css, ("max-width:820px", "max-width:480px")),
        ):
            for marker in markers:
                with self.subTest(marker=marker, stylesheet=source[:30]):
                    self.assertIn(marker, source)

    def test_inter_is_loaded_in_both_portals_and_used_as_the_shared_font(self):
        for name in ("templates/base.html", "templates/admin/base_admin.html"):
            with self.subTest(template=name):
                self.assertIn("family=Inter:wght@400;500;600;700;800", (PROJECT_ROOT / name).read_text())
        style_css = (PROJECT_ROOT / "static/css/style.css").read_text()
        self.assertIn("font-family: Inter", style_css)
        self.assertIn("--font-ui: Inter", self.theme_css)

    def test_responsive_typography_scale_and_long_catalog_titles_are_defined(self):
        for rule in (
            "font-size: clamp(36px, 3.1vw, 42px)",
            "font-size: clamp(25px, 2.1vw, 30px)",
            "font-size: clamp(19px, 1.45vw, 22px)",
            "font-size: 16px",
            "font-size: 15px",
            "font-size: 14px",
            "overflow-wrap: anywhere",
            "white-space: normal",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.theme_css)

    def test_shared_visual_system_covers_public_student_auth_and_admin_components(self):
        style_css = (PROJECT_ROOT / "static/css/style.css").read_text()
        admin_css = (PROJECT_ROOT / "static/css/admin.css").read_text()
        for token in (
            "--theme-radius-control: 10px",
            "--theme-radius-panel: 14px",
            "--theme-radius-card: 16px",
            "--theme-radius-hero: 22px",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.theme_css)

        for selector, source in (
            (".public-header", style_css),
            (".feature-card", style_css),
            (".auth-card", style_css),
            (".workspace-page", style_css),
            (".scholarship-card", style_css),
            (".result-card", style_css),
            (".saved-card", style_css),
            (".tracker-card", style_css),
            (".assistant-page", style_css),
            (".settings-card", style_css),
            (".ap-panel", admin_css),
            (".ap-table", admin_css),
        ):
            with self.subTest(component=selector):
                self.assertIn(selector, source)
                self.assertIn(selector, self.theme_css)

        for rule in (
            "border-radius: var(--theme-radius-card)",
            "border-radius: var(--theme-radius-control)",
            ":disabled",
            ".ap-table tbody tr:hover",
            ".admin-table tbody tr:hover",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.theme_css)

    def test_assistant_history_heading_stays_within_its_split_pane(self):
        self.assertIn("html[data-theme] .assistant-page .assistant-history-heading h1", self.theme_css)
        for rule in (
            "html[data-theme] .assistant-history-panel,",
            "html[data-theme] .assistant-chat-panel,",
            "font-size: clamp(19px, 1.45vw, 22px)",
            "overflow-wrap: anywhere",
            "html[data-theme] .assistant-suggestions button",
            "font-size: 14px",
            "html[data-theme] :is(.assistant-history-empty, .assistant-history-privacy, .assistant-message-text",
            "font-size: 15px",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.theme_css)

    def test_admin_tables_and_activity_rows_use_readable_wrapping_layouts(self):
        admin_css = (PROJECT_ROOT / "static/css/admin.css").read_text()
        self.assertIn("max-width:820px", admin_css)
        for rule in (
            ".admin-record-copy strong, .admin-record-copy small, .ap-record-copy strong, .ap-record-copy small",
            "overflow-wrap: anywhere",
            "white-space: normal",
            "font-size: 15px; font-weight: 650",
            ".ap-table th",
            "(max-width: 900px)",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.theme_css)

    def test_dashboard_layout_has_reflow_and_wrapping_guards(self):
        dashboard = (PROJECT_ROOT / "templates/dashboard.html").read_text()
        for selector in (
            'class="welcome-banner"',
            'class="metric-grid"',
            'class="match-row"',
            'class="profile-progress-content"',
        ):
            with self.subTest(component=selector):
                self.assertIn(selector, dashboard)

        for rule in (
            "grid-template-columns: minmax(0, 1.2fr) minmax(220px, .8fr)",
            "overflow: visible",
            "grid-template-rows: auto auto minmax(1.4em, 1fr) auto",
            "overflow-wrap: anywhere",
            "flex: 1 1 0",
            "flex-shrink: 0",
            "@media (max-width: 1040px)",
            "@media (max-width: 820px)",
            "@media (max-width: 620px)",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.theme_css)

    def test_dashboard_content_is_not_clipped_by_layout_safety_rules(self):
        self.assertIn("html[data-theme] .welcome-banner {", self.theme_css)
        self.assertIn("html[data-theme] .metric-card {", self.theme_css)
        self.assertIn("html[data-theme] .match-copy :is(strong, small) {", self.theme_css)
        self.assertNotIn("html[data-theme] .welcome-banner {\n  overflow: hidden", self.theme_css)
        self.assertNotIn("html[data-theme] .metric-card {\n  overflow: hidden", self.theme_css)

    def test_dashboard_mismatch_note_has_clear_space_after_metric_cards(self):
        self.assertIn(".metric-grid + .matching-count-note", self.theme_css)
        self.assertIn("margin: 12px 0 22px", self.theme_css)

    def test_theme_palettes_are_light_and_dark_only(self):
        def palette(name):
            selector = r":root" if name == "light" else rf'html\[data-theme="{re.escape(name)}"\]'
            block = re.search(rf'{selector}\s*\{{([^}}]*)\}}', self.theme_css).group(1)
            return dict(re.findall(r"--(theme-[\w-]+):\s*(#[0-9a-fA-F]{6})", block))

        self.assertEqual(palette("light")["theme-workspace"], "#f7f8fa")
        self.assertEqual(palette("dark")["theme-workspace"], "#0d0f14")
        for retired_theme in ("sand", "forest", "neon-dark", "neon-light"):
            self.assertNotIn(f'html[data-theme="{retired_theme}"]', self.theme_css)

    def test_high_contrast_preferences_cover_light_and_dark_themes(self):
        accessibility_css = (PROJECT_ROOT / "static/css/accessibility.css").read_text()
        self.assertIn('html[data-theme]:not([data-theme="dark"])', accessibility_css)
        self.assertIn('html[data-theme="dark"]', accessibility_css)
        self.assertNotIn('html[data-theme="neon-dark"]', accessibility_css)

    def test_theme_text_and_primary_button_pairs_meet_wcag_aa_contrast(self):
        palette_blocks = re.findall(
            r'(?s)(?::root|html\[data-theme="(light|dark)"\])\s*\{([^}]*)\}',
            self.theme_css,
        )
        palettes = {}
        for name, block in palette_blocks:
            palette_name = name or "light"
            palette = dict(re.findall(r"--(theme-[\w-]+):\s*(#[0-9a-fA-F]{6})", block))
            if palette:
                palettes[palette_name] = palette

        self.assertEqual(set(palettes), {"light", "dark"})
        for name, palette in palettes.items():
            with self.subTest(theme=name):
                self.assertGreaterEqual(_contrast_ratio(palette["theme-ink"], palette["theme-workspace"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-ink"], palette["theme-surface"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-muted"], palette["theme-workspace"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-muted"], palette["theme-surface"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-subtle"], palette["theme-workspace"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-subtle"], palette["theme-surface"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-primary"], palette["theme-surface"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-primary-contrast"], palette["theme-primary"]), 4.5)
                self.assertGreaterEqual(_contrast_ratio(palette["theme-accent"], palette["theme-surface"]), 4.5)
                for status in ("success", "warning", "danger", "info"):
                    self.assertGreaterEqual(
                        _contrast_ratio(palette[f"theme-{status}-text"], palette[f"theme-{status}-bg"]),
                        4.5,
                    )

    def test_all_jinja_templates_parse_after_shared_layout_updates(self):
        from jinja2 import Environment

        environment = Environment()
        for template_path in (PROJECT_ROOT / "templates").rglob("*.html"):
            with self.subTest(template=template_path.relative_to(PROJECT_ROOT)):
                environment.parse(template_path.read_text())


if __name__ == "__main__":
    unittest.main()
