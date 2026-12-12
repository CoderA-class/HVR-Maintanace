import json
import hashlib
import os
import re
import time
import unittest
from unittest.mock import patch
from pathlib import Path

from werkzeug.exceptions import BadRequest, NotFound


class MobileRoomActionTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "FLASK_SECRET_KEY": "a-very-strong-test-secret-key-for-unit-tests",
                "DATABASE_BACKEND": "supabase",
                "SUPABASE_DB_URL": "postgresql://user:pw@pooler.example:6543/postgres",
                "SUPABASE_ANON_KEY": "test-public-anon-key",
            },
        )
        self.environment.start()
        from app import create_app

        self.app = create_app()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session.update(
                user_id=1,
                username="tester",
                role="STAFF",
                _session_version=1,
                _checked_at=time.time(),
                _csrf="test-token",
            )

    def tearDown(self):
        self.environment.stop()

    def test_all_templates_compile(self):
        for template_name in self.app.jinja_env.list_templates():
            with self.subTest(template=template_name):
                self.app.jinja_env.get_template(template_name)

    def test_security_headers_include_csp_and_coop(self):
        with self.client.session_transaction() as session:
            session.clear()
        response = self.client.get("/login", base_url="https://localhost")

        self.assertEqual(response.status_code, 200)
        self.assertIn("script-src 'self'", response.headers["Content-Security-Policy"])
        self.assertNotIn(
            "unsafe-inline",
            response.headers["Content-Security-Policy"].split("script-src", 1)[1].split(";", 1)[0],
        )
        self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin")

    def test_coop_header_is_omitted_for_insecure_http_origins(self):
        with self.client.session_transaction() as session:
            session.clear()
        response = self.client.get("/login", base_url="http://192.0.2.21:5222")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Cross-Origin-Opener-Policy", response.headers)

    def test_base_template_does_not_preload_font_with_mismatched_url(self):
        project_root = Path(__file__).parents[1]
        base_template = (project_root / "app" / "templates" / "base.html").read_text(
            encoding="utf-8"
        )
        design_styles = (
            project_root / "public" / "static" / "css" / "design-system.css"
        ).read_text(encoding="utf-8")

        self.assertNotIn('rel="preload"', base_template)
        self.assertIn('font-family: "Inter";', design_styles)

    def test_csrf_failures_have_html_and_json_messages(self):
        html_response = self.client.post("/logout", data={"_csrf": "wrong"})
        json_response = self.client.post(
            "/logout", data={"_csrf": "wrong"}, headers={"X-Requested-With": "XMLHttpRequest"}
        )

        self.assertEqual(html_response.status_code, 400)
        self.assertIn("Your session expired", html_response.get_data(as_text=True))
        self.assertEqual(json_response.status_code, 400)
        self.assertIn("reload the page and try again", json_response.get_json()["error"])

    def test_room_qr_url_rejects_untrusted_host_header(self):
        from app.routes.rooms import room_url

        with patch.dict(os.environ, {"APP_BASE_URL": "", "APP_ALLOWED_HOSTS": ""}):
            with self.app.test_request_context("/", headers={"Host": "attacker.invalid"}):
                with self.assertRaises(BadRequest):
                    room_url("101")

    def test_room_choice_modal_has_contrasting_actions_and_mobile_bounds(self):
        project_root = Path(__file__).parents[1]
        app_styles = (project_root / "public" / "static" / "css" / "app.css").read_text(
            encoding="utf-8"
        )
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )

        with patch(
            "app.routes.rooms.get_room",
            return_value={
                "code": "101",
                "name": "Room 101",
                "section_name": "Dormitory",
                "level_name": "First floor",
            },
        ):
            response = self.client.get("/room/101/start")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn("Inspection", markup)
        self.assertIn("Condition check", markup)
        first_action_styles = app_styles.split(".room-choice-actions .btn:first-child {", 1)[
            1
        ].split("}", 1)[0]
        second_action_styles = app_styles.split(".room-choice-actions .btn:last-child {", 1)[
            1
        ].split("}", 1)[0]
        self.assertIn("background: var(--accent);", first_action_styles)
        self.assertIn("color: var(--on-accent);", first_action_styles)
        self.assertIn("background: var(--accent-soft);", second_action_styles)
        self.assertIn("color: var(--fg);", second_action_styles)
        self.assertIn("dialog.room-choice-modal {", mobile_styles)
        self.assertIn("overflow-y: auto;", mobile_styles)
        self.assertIn("var(--safe-t)", mobile_styles)

    def test_room_qr_host_allowlist_includes_port(self):
        from app.routes.rooms import room_url

        with patch.dict(
            os.environ,
            {"APP_BASE_URL": "", "APP_ALLOWED_HOSTS": "internal.example:5222"},
        ):
            with self.app.test_request_context("/", headers={"Host": "internal.example:8443"}):
                with self.assertRaises(BadRequest):
                    room_url("101")
            with self.app.test_request_context("/", headers={"Host": "internal.example:5222"}):
                self.assertTrue(room_url("101").startswith("http://internal.example:5222/"))

    def test_uploaded_floorplans_use_authenticated_versionable_route(self):
        response = self.client.get("/floorplans/seuns_bottom.svg?v=contenthash")

        self.assertEqual(response.status_code, 200)
        self.assertIn("must-revalidate", response.headers["Cache-Control"])
        response.close()
        dashboard_script = (
            Path(__file__).parents[1] / "public" / "static" / "JS" / "dashboard.js"
        ).read_text(encoding="utf-8")
        worker = (Path(__file__).parents[1] / "public" / "service-worker.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("floorplanUrls[key]", dashboard_script)
        self.assertNotIn("Date.now()", dashboard_script)
        self.assertIn("url.pathname.startsWith('/floorplans/')", worker)

    def test_check_photo_upload_url_is_csrf_protected_and_session_bound(self):
        submission_id = "a904fc8c-fb71-43c6-bfcb-adefaedceca6"
        path = f"{submission_id.replace('-', '')}/0123456789abcdef0123456789abcdef.jpg"
        with (
            patch("app.routes.checks.storage_configured", return_value=True),
            patch(
                "app.routes.checks.create_check_image_upload",
                return_value={
                    "storage_path": path,
                    "upload_url": "https://project.supabase.co/signed",
                },
            ),
        ):
            response = self.client.post(
                "/checks/images/upload-url",
                json={"submission_id": submission_id, "image_index": 0},
                headers={"X-CSRF-Token": "test-token"},
            )
            retry_response = self.client.post(
                "/checks/images/upload-url",
                json={"submission_id": submission_id, "image_index": 0},
                headers={"X-CSRF-Token": "test-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["enabled"])
        self.assertFalse(response.get_json()["upsert"])
        with self.client.session_transaction() as session:
            self.assertEqual(
                session["_pending_check_image_uploads"][submission_id.replace("-", "")],
                [path],
            )

        self.assertEqual(retry_response.status_code, 200)
        self.assertTrue(retry_response.get_json()["upsert"])

    def test_check_photo_upload_url_rejects_missing_csrf(self):
        with patch("app.routes.checks.storage_configured", return_value=True):
            response = self.client.post(
                "/checks/images/upload-url",
                json={
                    "submission_id": "a904fc8c-fb71-43c6-bfcb-adefaedceca6",
                    "image_index": 0,
                },
            )

        self.assertEqual(response.status_code, 400)

    def test_staff_room_detail_hides_admin_only_occupants_and_tickets(self):
        detail = {
            "room": "101",
            "occupant": "Resident Name",
            "tickets": [{"title": "Private issue"}],
            "inspection": [],
            "condition": [],
            "inventory": [],
        }
        with patch("app.routes.dashboard.get_room_detail", return_value=detail.copy()):
            staff_response = self.client.get("/api/room/101")
        self.assertEqual(staff_response.status_code, 200)
        self.assertNotIn("occupant", staff_response.get_json())
        self.assertNotIn("tickets", staff_response.get_json())

        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        with patch("app.routes.dashboard.get_room_detail", return_value=detail.copy()):
            admin_response = self.client.get("/api/room/101")
        self.assertEqual(admin_response.get_json()["occupant"], "Resident Name")
        self.assertEqual(admin_response.get_json()["tickets"][0]["title"], "Private issue")

    def test_maintenance_back_redirect_only_accepts_maintenance_path(self):
        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        with patch("app.routes.maintenance.update_ticket_status", return_value=True):
            response = self.client.post(
                "/maintenance/10/status",
                data={"_csrf": "test-token", "status": "OPEN", "back": "/maintenance-evil"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/maintenance")

    def test_expired_session_version_is_invalidated(self):
        with self.client.session_transaction() as session:
            session["_checked_at"] = 0
            session["_session_version"] = 1
        with patch(
            "app.routes.auth.query_one",
            return_value={
                "username": "tester",
                "full_name": "Test",
                "is_active": True,
                "session_version": 2,
                "role": "STAFF",
            },
        ):
            response = self.client.get("/api/room-status")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json(), {"error": "authentication required"})

    def test_logout_clears_user_scoped_offline_records(self):
        project = Path(__file__).parents[1]
        offline_script = (project / "public" / "static" / "JS" / "offline.js").read_text(
            encoding="utf-8"
        )
        store_script = (project / "public" / "static" / "JS" / "offline-store.js").read_text(
            encoding="utf-8"
        )
        layout = (project / "app" / "templates" / "layout.html").read_text(encoding="utf-8")

        self.assertIn("storage.removeUserData(userId)", offline_script)
        self.assertIn("Signing out will delete", offline_script)
        self.assertIn("String(record.userId) === String(userId)", store_script)
        self.assertGreaterEqual(layout.count("data-offline-logout"), 2)

    def test_login_renders_branded_layout_and_sign_in_fields(self):
        with self.client.session_transaction() as session:
            session.clear()

        response = self.client.get("/login")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('class="login-page"', markup)
        self.assertIn('class="login-card"', markup)
        self.assertIn("Use your staff account to continue.", markup)
        self.assertIn('id="username"', markup)
        self.assertIn('id="password"', markup)
        self.assertIn('data-password-toggle="password"', markup)
        self.assertRegex(markup, r"css/login-simple\.css\?v=[a-f0-9]{16}")
        self.assertRegex(markup, r"JS/app\.js\?v=[a-f0-9]{16}")

    def test_admin_user_form_renders_password_policy_visibility_and_confirmation(self):
        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        with patch(
            "app.routes.admin.query_all",
            side_effect=[[], [{"code": "ADMIN"}, {"code": "STAFF"}]],
        ):
            response = self.client.get("/admin/users")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('data-user-existing="false"', markup)
        self.assertIn('data-password-toggle="user-password"', markup)
        self.assertIn('data-password-toggle="user-password-confirm"', markup)
        self.assertIn('minlength="10"', markup)
        self.assertIn("Use at least 10 characters.", markup)
        self.assertIn('id="action-confirm-dialog"', markup)

    def test_manage_rooms_uses_section_name_for_room_category(self):
        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        rooms = [
            {
                "code": "KIT-1",
                "name": "Room KIT-1",
                "occupant_name": "Ms. Smith\nMr. Jones",
                "section_name": "Kitchen",
                "level_name": "Ground floor",
            },
            {
                "code": "B-1",
                "name": "Room B-1",
                "section_name": "Bathrooms",
                "level_name": "Ground floor",
            },
        ]
        with patch("app.routes.admin._admin_floorplans", return_value=([], [], rooms)):
            response = self.client.get("/admin/floorplans")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn('<article class="managed-room-card" data-room-category="kitchen">', markup)
        self.assertIn('<article class="managed-room-card" data-room-category="bathroom">', markup)
        self.assertIn("Assigned people", markup)
        self.assertIn("Ms. Smith\nMr. Jones", markup)
        self.assertIn('id="room-expand-button"', markup)
        app_script = (Path(__file__).parents[1] / "public" / "static" / "JS" / "app.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("matchingRooms.length <= 5", app_script)
        self.assertIn("Show fewer rooms", app_script)

    def test_hidden_empty_states_remain_hidden(self):
        app_css = Path(__file__).parents[1] / "public" / "static" / "css" / "app.css"
        styles = app_css.read_text(encoding="utf-8")

        self.assertIn(".empty-state[hidden] { display: none !important; }", styles)

    def test_mobile_reports_and_checks_use_compact_room_cards(self):
        from datetime import date

        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        report = {
            "record_id": 9,
            "submitted_at": None,
            "record_type": "CONDITION",
            "person": "Inspector",
            "summary": "Completed",
            "status": "Submitted",
            "room": "101",
            "submitted_by": "tester",
        }
        period = {"label": "Q4 2026", "due": date(2026, 12, 31), "days_left": 12}
        room = {
            "code": "101",
            "section_name": "Dormitories",
            "level_name": "Ground",
            "condition_done": None,
            "inspection_done": None,
        }
        with patch(
            "app.routes.exports.query_all", side_effect=[[{"total": 1}], [report], []]
        ):
            reports_response = self.client.get("/reports")
        with patch(
            "app.routes.checks.compliance_rows", return_value=([room], period, period)
        ):
            schedule_response = self.client.get("/schedule")
        styles_response = self.client.get("/assets/app.bundle.css")
        reports = reports_response.get_data(as_text=True)
        schedule = schedule_response.get_data(as_text=True)
        styles = styles_response.get_data(as_text=True)

        self.assertEqual(reports_response.status_code, 200)
        self.assertEqual(schedule_response.status_code, 200)
        self.assertEqual(styles_response.status_code, 200)
        self.assertIn('class="report-date"', reports)
        self.assertIn('class="report-type"', reports)
        self.assertIn('class="report-room"', reports)
        self.assertNotIn("data-label=", reports)
        self.assertIn('<span class="report-view-label">View</span>', reports)
        self.assertIn('class="table schedule-table" id="schedule-table"', schedule)
        self.assertIn('<span class="schedule-mobile-label">Condition check</span>', schedule)
        self.assertIn('<span class="schedule-mobile-label">Inspection</span>', schedule)
        self.assertIn('grid-template-areas: "date view" "type view" "room view";', styles)
        self.assertIn(".schedule-table tbody tr:not(.table-empty-row)", styles)

    def test_sidebar_is_fixed_and_mobile_filters_are_centered(self):
        project_root = Path(__file__).parents[1]
        layout = (project_root / "app" / "templates" / "layout.html").read_text(encoding="utf-8")
        app_script = (project_root / "public" / "static" / "JS" / "app.js").read_text(
            encoding="utf-8"
        )
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile.css").read_text(
            encoding="utf-8"
        )
        app_styles = (project_root / "public" / "static" / "css" / "app.css").read_text(
            encoding="utf-8"
        )
        dashboard_styles = (project_root / "public" / "static" / "css" / "dashboard.css").read_text(
            encoding="utf-8"
        )
        design_styles = (
            project_root / "public" / "static" / "css" / "design-system.css"
        ).read_text(encoding="utf-8")
        schedule_template = (project_root / "app" / "templates" / "schedule.html").read_text(
            encoding="utf-8"
        )
        reports_template = (project_root / "app" / "templates" / "reports.html").read_text(
            encoding="utf-8"
        )

        self.assertNotIn("sidebar-toggle", layout)
        self.assertNotIn("nav-collapsed", app_script)
        self.assertIn('<dialog id="checks-filter-popup"', schedule_template)
        self.assertIn('<dialog id="schedule-search-popup"', schedule_template)
        self.assertIn('<dialog id="reports-filter-popup"', reports_template)
        self.assertIn("dialog.modal.app-popup[open]", mobile_styles)
        self.assertIn(
            "max-height: calc(100dvh - var(--safe-t) - var(--safe-b) - 24px);", mobile_styles
        )
        self.assertNotIn("border-left: 3px solid #6b91db;", dashboard_styles)
        self.assertNotIn("border-left: 4px solid var(--accent);", design_styles)
        self.assertIn(
            ".check-submit { margin-inline: -8px; padding: 8px 12px; bottom: -10px; }", app_styles
        )

    def test_schedule_filter_and_search_use_native_dialogs(self):
        project_root = Path(__file__).parents[1]
        schedule_template = (project_root / "app" / "templates" / "schedule.html").read_text(
            encoding="utf-8"
        )
        app_script = (project_root / "public" / "static" / "JS" / "app.js").read_text(
            encoding="utf-8"
        )
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile.css").read_text(
            encoding="utf-8"
        )

        self.assertIn('<dialog id="checks-filter-popup"', schedule_template)
        self.assertIn('<dialog id="schedule-search-popup"', schedule_template)
        self.assertIn("popup.showModal()", app_script)
        self.assertIn("popup.close()", app_script)
        self.assertNotIn("function positionPopup", app_script)
        self.assertNotIn("top: 50% !important;", mobile_styles)
        self.assertIn("dialog.modal.app-popup[open]", mobile_styles)

    def test_reports_filter_is_rendered_as_native_dialog(self):
        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        with patch(
            "app.routes.exports.query_all",
            side_effect=[[{"total": 0}], [], [{"code": "101", "name": "Room 101"}]],
        ):
            response = self.client.get("/reports")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn(
            '<dialog id="reports-filter-popup" class="modal app-popup filter-popup report-filter-popup"',
            markup,
        )
        self.assertIn('data-popup-trigger="reports-filter-popup"', markup)

    def test_desktop_pages_scroll_and_sidebar_uses_shared_theme(self):
        project_root = Path(__file__).parents[1]
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )
        design_styles = (
            project_root / "public" / "static" / "css" / "design-system.css"
        ).read_text(encoding="utf-8")
        layout = (project_root / "app" / "templates" / "layout.html").read_text(encoding="utf-8")

        self.assertIn("overflow-y: auto;", mobile_styles)
        self.assertIn(
            ".page.check-form-page { display: flex; flex-direction: column; overflow: hidden; }",
            mobile_styles,
        )
        self.assertIn(
            ".check-form-body { flex: 1 1 auto; min-height: 0; overflow: auto;", mobile_styles
        )
        self.assertIn(
            ".room-edit-scroll { display: flex; flex: 1 1 auto; flex-direction: column; min-height: 0; overflow: auto;",
            mobile_styles,
        )
        self.assertIn(
            ".page { display: block; height: auto; min-height: 0; overflow: visible; }",
            mobile_styles,
        )
        self.assertIn("width: 248px;", mobile_styles)
        self.assertIn("min-height: 46px;", mobile_styles)
        self.assertIn("padding: 4px 10px;", mobile_styles)
        self.assertIn("background: var(--brand-soft);", mobile_styles)
        self.assertIn("--brand: #2f6eaa;", design_styles)
        self.assertIn("--canvas: #f3f6fa;", design_styles)
        self.assertIn(
            ".page.inventory-page,\n    .page.checklist-admin-page { overflow-y: auto; }",
            mobile_styles,
        )
        self.assertIn(
            ".checklist-category-list { flex: 0 0 auto; overflow: visible; }", mobile_styles
        )
        self.assertIn("static_asset('css/app.bundle.css')", layout)

    def test_dashboard_recent_report_view_icon_has_explicit_dimensions_and_stroke(self):
        project_root = Path(__file__).parents[1]
        dashboard_template = (project_root / "app" / "templates" / "dashboard.html").read_text(
            encoding="utf-8"
        )
        dashboard_css = (project_root / "public" / "static" / "css" / "dashboard.css").read_text(
            encoding="utf-8"
        )

        self.assertIn('class="recent-report-view-icon"', dashboard_template)
        self.assertIn(".recent-report-view-icon {", dashboard_css)
        self.assertIn("width: 18px;", dashboard_css)
        self.assertIn("height: 18px;", dashboard_css)
        self.assertIn("fill: none;", dashboard_css)
        self.assertIn("stroke: currentColor;", dashboard_css)

    def test_dashboard_removes_view_switch_status_cues_and_zoom(self):
        project_root = Path(__file__).parents[1]
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )
        dashboard_styles = (project_root / "public" / "static" / "css" / "dashboard.css").read_text(
            encoding="utf-8"
        )
        dashboard_script = (project_root / "public" / "static" / "JS" / "dashboard.js").read_text(
            encoding="utf-8"
        )
        dashboard_template = (project_root / "app" / "templates" / "dashboard.html").read_text(
            encoding="utf-8"
        )
        bundle_response = self.client.get("/assets/app.bundle.css")
        bundle_css = bundle_response.get_data(as_text=True)

        self.assertEqual(bundle_response.status_code, 200)
        self.assertIn('grid-template-areas: "plan summary";', bundle_css)
        self.assertIn("minmax(290px, .72fr)", bundle_css)
        self.assertIn("fill: #dce5ed;", bundle_css)
        self.assertNotIn('id="plan-map-toggle"', dashboard_template)
        self.assertNotIn('id="plan-list-toggle"', dashboard_template)
        self.assertNotIn('class="room-status-legend"', dashboard_template)
        self.assertNotIn('id="status-warning"', dashboard_template)
        self.assertIn('class="room-search-input-wrap"', dashboard_template)
        self.assertIn('grid-template-areas: "plan summary";', mobile_styles)
        self.assertIn(".fp-room path {", dashboard_styles)
        self.assertIn("fill: #dce5ed;", dashboard_styles)
        self.assertNotIn('grid-template-areas: "summary plan";', mobile_styles)
        self.assertIn("#room-modal #modal-badge", mobile_styles)
        self.assertNotIn("plan-view-controls", dashboard_template)
        self.assertNotIn('id="plan-zoom-in"', dashboard_template)
        self.assertNotIn('id="plan-zoom-reset"', dashboard_template)
        self.assertNotIn("plan-list-toggle", dashboard_script)
        self.assertNotIn("plan-map-toggle", dashboard_script)
        self.assertNotIn("buildRoomList", dashboard_script)
        self.assertNotIn("g.dataset.status =", dashboard_script)
        self.assertNotIn("zoomLevel", dashboard_script)
        self.assertNotIn("touchGesture", dashboard_script)

    def test_room_lookup_redirects_to_room_task_picker(self):
        with patch("app.routes.rooms.get_room", return_value={"code": "A-12"}) as get_room:
            response = self.client.post(
                "/room/lookup",
                data={"_csrf": "test-token", "room_code": "A-12"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/room/A-12")
        get_room.assert_called_once_with("A-12")

    def test_room_lookup_rejects_an_invalid_code(self):
        with patch("app.routes.rooms.get_room") as get_room:
            response = self.client.post(
                "/room/lookup",
                data={"_csrf": "test-token", "room_code": "../other"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")
        get_room.assert_not_called()

    def test_room_lookup_returns_to_dashboard_when_room_does_not_exist(self):
        with patch("app.routes.rooms.get_room", side_effect=NotFound):
            response = self.client.post(
                "/room/lookup",
                data={"_csrf": "test-token", "room_code": "MISSING"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")
        with self.client.session_transaction() as session:
            self.assertEqual(session["_flashes"][-1], ("bad", "Room not found."))

    def test_dashboard_renders_mobile_action_and_statistics(self):
        monthly_checks = [
            {
                "label": "Jan",
                "month": "January 2026",
                "inspections": 2,
                "condition_checks": 3,
                "inspection_height": 67,
                "condition_height": 100,
            }
        ]
        dashboard_data = {
            "floors": [],
            "floor_map": {},
            "can_check": True,
            "stats": {
                "inspections": 12,
                "condition_checks": 24,
                "open_maintenance": 3,
                "active_rooms": 18,
            },
            "monthly_checks": monthly_checks,
            "monthly_checks_description": "January 2026: 2 inspections, 3 condition checks",
            "recent_reports": [],
        }
        with patch("app.routes.dashboard.get_dashboard_data", return_value=dashboard_data):
            response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        mobile_nav = markup.split('<nav class="mbar', 1)[1].split("</nav>", 1)[0]
        self.assertLess(mobile_nav.index("Dashboard"), mobile_nav.index('id="mobile-action-open"'))
        self.assertLess(mobile_nav.index('id="mobile-action-open"'), mobile_nav.index("Account"))
        self.assertNotIn("Sign out", mobile_nav)
        header = markup.split('<header class="app-header">', 1)[1].split("</header>", 1)[0]
        self.assertIn('class="icon-btn mobile-logout"', header)
        self.assertIn("Sign out", header)
        self.assertIn(b"Scan QR code", response.data)
        self.assertIn(b"Enter room number", response.data)
        self.assertIn(b"Condition checks", response.data)
        self.assertIn(b">18</strong><span>Rooms</span>", response.data)
        self.assertIn('id="act-check" class="btn room-action-button condition-action"', markup)
        self.assertIn("<span>Condition check</span>", markup)
        self.assertIn("<span>Start inspection</span>", markup)
        self.assertIn("<span>Report a problem</span>", markup)
        self.assertIn("<span>Download PNG</span>", markup)
        self.assertIn("<span>Print label</span>", markup)
        self.assertRegex(markup, r"/assets/app\.bundle\.css\?v=[a-f0-9]{16}")
        self.assertRegex(markup, r"JS/dashboard\.js\?v=[a-f0-9]{16}")
        self.assertNotIn('id="plan-zoom-in"', markup)
        self.assertNotIn('id="plan-zoom-reset"', markup)
        self.assertRegex(markup, r"kitchen\.svg\?v=[a-f0-9]{16}")
        self.assertRegex(markup, r"JS/app\.js\?v=[a-f0-9]{16}")
        self.assertRegex(markup, r"JS/offline\.js\?v=[a-f0-9]{16}")
        self.assertNotRegex(markup, r"css/(?:app|dashboard|design-system|mobile|mobile-app)\.css\?v=")
        self.assertNotIn("css/polish.css", markup)
        self.assertNotIn('id="sidebar-toggle"', markup)
        self.assertIn("Skip to main content", markup)
        self.assertIn("your browser will ask to use the camera", markup)
        self.assertLess(
            markup.index('class="mobile-dashboard-stats"'),
            markup.index('class="dashboard-summary"'),
        )
        self.assertLess(
            markup.index('class="dashboard-summary"'), markup.index('class="plan-card"')
        )
        self.assertNotIn('class="dash-bar"', markup)
        self.assertNotIn('class="legend"', markup)
        self.assertNotIn('id="status-warning"', markup)
        self.assertNotIn('class="room-status-legend"', markup)
        self.assertNotIn('id="plan-map-toggle"', markup)
        self.assertNotIn('id="plan-list-toggle"', markup)
        self.assertIn('class="room-search-input-wrap"', markup)
        self.assertIn('id="check-session-notices"', markup)
        self.assertIn("checks-chart-bar inspection", markup)

    def test_mobile_app_assets_pwa_icons_and_accessible_status_badges(self):
        project_root = Path(__file__).parents[1]
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )
        design_styles = (
            project_root / "public" / "static" / "css" / "design-system.css"
        ).read_text(encoding="utf-8")
        dashboard_script = (project_root / "public" / "static" / "JS" / "dashboard.js").read_text(
            encoding="utf-8"
        )
        mobile_script = (project_root / "public" / "static" / "JS" / "mobile.js").read_text(
            encoding="utf-8"
        )
        service_worker = (project_root / "public" / "service-worker.js").read_text(encoding="utf-8")
        status_macro = (project_root / "app" / "templates" / "_macros.html").read_text(
            encoding="utf-8"
        )
        manifest = json.loads(
            (project_root / "public" / "static" / "manifest.webmanifest").read_text(
                encoding="utf-8"
            )
        )

        self.assertIn("@font-face", design_styles)
        self.assertIn("overflow-wrap: break-word", mobile_styles)
        self.assertIn("prefers-reduced-motion: reduce", mobile_styles)
        self.assertIn("window.loadStatuses = loadStatuses", dashboard_script)
        self.assertIn("if (distance > 110 && dialog.open) dialog.close()", mobile_script)
        self.assertIn("navigator.vibrate?.(8)", mobile_script)
        self.assertIn("const CACHE_NAME = 'hvr-static-vercel-v1';", service_worker)
        self.assertIn("const CACHED_ASSETS = [", service_worker)
        generated_worker = self.client.get("/service-worker.js").get_data(as_text=True)
        self.assertEqual(generated_worker, service_worker)
        self.assertIn("importScripts('/static/JS/offline-store.js?v=", generated_worker)
        self.assertIn("cache.put(request, response.clone())", generated_worker)
        self.assertIn("new BarcodeDetector({ formats: ['qr_code'] })", mobile_script)
        self.assertIn("const qrPhoto = document.getElementById('mobile-qr-photo')", mobile_script)
        offline_script = (project_root / "public" / "static" / "JS" / "offline.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("xhr.setRequestHeader('apikey', apiKey)", offline_script)
        self.assertIn("xhr.setRequestHeader('Authorization', `Bearer ${apiKey}`)", offline_script)
        self.assertNotIn("ignoreSearch: true", service_worker)
        self.assertIn("'SUBMITTED': ('submitted', 'Submitted', '')", status_macro)
        self.assertNotIn("Submited", status_macro)
        self.assertEqual(manifest["orientation"], "any")
        self.assertTrue(any(icon["purpose"] == "maskable" for icon in manifest["icons"]))
        vercel = json.loads((project_root / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(vercel["regions"], ["lhr1"])
        function = vercel["functions"]["main.py"]
        self.assertEqual(function["maxDuration"], 60)
        self.assertIn("public/**", function["includeFiles"])
        self.assertIn("no-cache", str(vercel["headers"][0]))
        for path in (
            "JS/offline-store.js",
            "offline.html",
            "css/offline.css",
            "JS/offline-page.js",
        ):
            with self.app.test_request_context("/"):
                self.assertIn(self.app.jinja_env.globals["static_asset"](path), service_worker)
        for icon in ("icon-180.png", "icon-192.png", "icon-512.png", "icon-maskable-512.png"):
            self.assertTrue((project_root / "public" / "static" / "img" / icon).is_file(), icon)
        font_response = self.client.get("/static/fonts/InterVariable.woff2")
        icon_response = self.client.get("/static/img/icon-maskable-512.png")
        self.addCleanup(font_response.close)
        self.addCleanup(icon_response.close)
        self.assertEqual(font_response.status_code, 200)
        self.assertEqual(icon_response.status_code, 200)

    def test_static_asset_helper_hashes_content(self):
        asset_path = Path(self.app.static_folder) / "css" / "app.css"
        expected = hashlib.sha256(asset_path.read_bytes()).hexdigest()[:16]
        with self.app.test_request_context("/"):
            asset_url = self.app.jinja_env.globals["static_asset"]("css/app.css")

        self.assertEqual(asset_url.rsplit("=", 1)[1], expected)

    def test_dashboard_in_progress_card_has_hidden_state_and_mobile_layout(self):
        project_root = Path(__file__).parents[1]
        dashboard_styles = (project_root / "public" / "static" / "css" / "dashboard.css").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            ".check-session-notices[hidden] { display: none !important; }", dashboard_styles
        )
        self.assertIn(".check-session-item {", dashboard_styles)
        self.assertIn(".check-session-item > div { min-width: 0; }", dashboard_styles)
        self.assertIn(".draft-resume { justify-self: end;", dashboard_styles)
        self.assertIn("@media (max-width: 560px)", dashboard_styles)
        self.assertIn(
            ".check-session-item { grid-template-columns: minmax(0, 1fr);", dashboard_styles
        )

    def test_admin_mobile_navigation_shows_dashboard_checks_action_reports_and_pages(self):
        monthly_checks = [
            {
                "label": "Jan",
                "month": "January 2026",
                "inspections": 2,
                "condition_checks": 3,
                "inspection_height": 67,
                "condition_height": 100,
            }
        ]
        dashboard_data = {
            "floors": [],
            "floor_map": {},
            "can_check": True,
            "stats": {
                "inspections": 0,
                "condition_checks": 0,
                "open_maintenance": 0,
                "active_rooms": 0,
                "open_tickets": 0,
                "in_progress_tickets": 0,
                "open_percent": 0,
                "in_progress_percent": 0,
            },
            "monthly_checks": monthly_checks,
            "monthly_checks_description": "January 2026: 2 inspections, 3 condition checks",
            "recent_reports": [],
        }
        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        with patch("app.routes.dashboard.get_dashboard_data", return_value=dashboard_data):
            response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        mobile_nav = markup.split('<nav class="mbar', 1)[1].split("</nav>", 1)[0]
        labels = [
            "Dashboard",
            ">Checks</span>",
            'id="mobile-action-open"',
            ">Reports</span>",
            ">Pages</span>",
        ]
        positions = [mobile_nav.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn(">Account</span>", mobile_nav)
        self.assertNotIn("Sign out", mobile_nav)
        self.assertIn('id="pages-open"', mobile_nav)
        self.assertNotIn(">Admin</span>", mobile_nav)
        self.assertNotIn(">More</span>", mobile_nav)
        self.assertIn('<h2 id="pages-title">Pages</h2>', markup)
        for label in (
            "Checks",
            "Maintenance",
            "Reports",
            "Manage rooms",
            "Manage users",
            "Checklist items",
        ):
            self.assertIn(label, markup)
        self.assertIn('id="mobile-action-sheet"', markup)
        self.assertIn('<nav class="mbar mbar-admin"', markup)
        self.assertIn("No active requests", markup)
        self.assertIn("No reports yet", markup)
        header = markup.split('<header class="app-header">', 1)[1].split("</header>", 1)[0]
        self.assertIn("Sign out", header)
        self.assertLess(
            markup.index('class="mobile-dashboard-stats"'),
            markup.index('class="dashboard-summary"'),
        )
        self.assertLess(
            markup.index('class="dashboard-summary"'), markup.index('class="plan-card"')
        )
        self.assertIn("checks-chart-bar inspection", markup)

    def test_dashboard_shows_empty_states_when_no_activity_exists(self):
        dashboard_data = {
            "floors": [],
            "floor_map": {},
            "can_check": True,
            "stats": {
                "inspections": 0,
                "condition_checks": 0,
                "open_maintenance": 0,
                "active_rooms": 0,
                "open_tickets": 0,
                "in_progress_tickets": 0,
                "open_percent": 0,
                "in_progress_percent": 0,
            },
            "monthly_checks": [
                {
                    "label": "Jan",
                    "month": "January 2026",
                    "inspections": 0,
                    "condition_checks": 0,
                    "inspection_height": 0,
                    "condition_height": 0,
                }
            ],
            "monthly_checks_description": "No checks recorded",
            "recent_reports": [],
        }
        with self.client.session_transaction() as session:
            session["role"] = "ADMIN"
        with patch("app.routes.dashboard.get_dashboard_data", return_value=dashboard_data):
            response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        self.assertIn("No checks in the last six months", markup)
        self.assertIn("No reports yet", markup)
        self.assertIn("No active requests", markup)
        self.assertNotIn("All clear", markup)
        self.assertNotIn('class="checks-chart"', markup)

    def test_staff_dashboard_data_includes_monthly_checks_for_shared_chart(self):
        from app.services import dashboard_service

        monthly_checks = [{"label": "Jan", "inspections": 2, "condition_checks": 3}]
        stats = {
            "inspections": 2,
            "condition_checks": 3,
            "open_maintenance": 0,
            "active_rooms": 18,
        }
        with (
            patch.object(dashboard_service, "get_floors", return_value=[]),
            patch.object(dashboard_service, "_get_dashboard_stats", return_value=stats),
            patch.object(
                dashboard_service,
                "_get_monthly_checks",
                return_value=(monthly_checks, "January summary"),
            ) as monthly,
            patch.object(dashboard_service, "_get_recent_reports") as reports,
        ):
            data = dashboard_service.get_dashboard_data(is_admin=False)

        self.assertEqual(data["monthly_checks"], monthly_checks)
        self.assertEqual(data["monthly_checks_description"], "January summary")
        monthly.assert_called_once_with()
        reports.assert_not_called()

    def test_mobile_dashboard_styles_allow_the_floorplan_to_fit(self):
        mobile_css = Path(__file__).parents[1] / "public" / "static" / "css" / "mobile.css"
        styles = mobile_css.read_text(encoding="utf-8")

        self.assertIn(".dash { flex: 0 0 auto; width: 100%; height: auto;", styles)
        self.assertIn(".dash .plan svg { width: 100%; height: auto; min-width: 0;", styles)

    def test_mobile_dashboard_shell_allows_document_scrolling(self):
        mobile_css = Path(__file__).parents[1] / "public" / "static" / "css" / "mobile.css"
        styles = mobile_css.read_text(encoding="utf-8")

        self.assertIn(
            ".shell { display: block; height: auto; min-height: 100vh; min-height: 100dvh; overflow: visible; }",
            styles,
        )
        self.assertIn("display: flex; flex-direction: column; width: 100%; height: auto;", styles)
        self.assertIn("min-height: 100vh; min-height: 100dvh; overflow: visible;", styles)
        self.assertIn(
            ".dash { flex: 0 0 auto; width: 100%; height: auto; min-height: 0; overflow: visible; }",
            styles,
        )

    def test_floorplan_svg_groups_keep_room_controls_accessible(self):
        static_dir = Path(__file__).parents[1] / "public" / "static"
        floorplans = [
            static_dir / "kitchen.svg",
            *(
                static_dir / "floorplans" / name
                for name in (
                    "dogters_bottom.svg",
                    "dogters_top.svg",
                    "seuns_bottom.svg",
                    "seuns_top.svg",
                )
            ),
        ]

        for floorplan in floorplans:
            with self.subTest(floorplan=floorplan.name):
                markup = floorplan.read_text(encoding="utf-8")
                root = markup.splitlines()[0]
                self.assertIn('role="group" aria-label=', root)
                self.assertNotIn('role="img"', root)
                self.assertIn('tabindex="0" role="button"', markup)

    def test_admin_password_fields_explain_length_and_have_visibility_controls(self):
        template = (Path(__file__).parents[1] / "app" / "templates" / "admin_users.html").read_text(
            encoding="utf-8"
        )

        self.assertIn('minlength="10"', template)
        self.assertIn("Use at least 10 characters.", template)
        self.assertIn('data-password-toggle="user-password"', template)
        self.assertIn('data-password-toggle="user-password-confirm"', template)

    def test_dashboard_inventory_table_keeps_headings_readable_in_narrow_panels(self):
        project_root = Path(__file__).parents[1]
        dashboard_script = (project_root / "public" / "static" / "JS" / "dashboard.js").read_text(
            encoding="utf-8"
        )
        dashboard_styles = (project_root / "public" / "static" / "css" / "dashboard.css").read_text(
            encoding="utf-8"
        )
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )

        self.assertIn("inventory-condition-table", dashboard_script)
        self.assertIn("#tab-inventory {", dashboard_styles)
        self.assertIn("width: max(100%, 560px);", dashboard_styles)
        self.assertIn("word-break: normal;", dashboard_styles)
        self.assertIn(
            "#room-modal .detail-section:first-child { grid-column: 1 / -1; }", dashboard_styles
        )
        self.assertIn("#room-modal .detail-table.inventory-condition-table {", dashboard_styles)
        self.assertIn("width: 100%;", dashboard_styles)
        self.assertIn("table-layout: fixed;", dashboard_styles)
        self.assertIn(".detail-table.inventory-condition-table thead", mobile_styles)
        self.assertIn(".detail-content { overflow-x: auto;", mobile_styles)
        self.assertIn(".detail-content .detail-table thead {", mobile_styles)
        self.assertIn(".detail-content .detail-table td {", mobile_styles)

        dashboard_data = {
            "floors": [],
            "floor_map": {},
            "can_check": True,
            "stats": {
                "inspections": 0,
                "condition_checks": 0,
                "open_maintenance": 0,
                "active_rooms": 0,
            },
            "monthly_checks": [],
            "monthly_checks_description": "",
            "recent_reports": [],
        }
        with patch("app.routes.dashboard.get_dashboard_data", return_value=dashboard_data):
            response = self.client.get("/dashboard")
        markup = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        inventory_position = markup.index("<h3>Inventory &amp; condition</h3>")
        maintenance_position = markup.index("<h3>Maintenance</h3>")
        inspection_position = markup.index("<h3>Inspection</h3>")
        self.assertLess(inventory_position, maintenance_position)
        self.assertLess(maintenance_position, inspection_position)

    def test_desktop_room_modal_and_maintenance_summary_layout(self):
        project_root = Path(__file__).parents[1]
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )
        dashboard_template = (project_root / "app" / "templates" / "dashboard.html").read_text(
            encoding="utf-8"
        )
        bundle_response = self.client.get("/assets/app.bundle.css")
        bundle_css = bundle_response.get_data(as_text=True)
        maintenance_rules = re.findall(r"\.maintenance-summary\s*\{([^}]*)\}", bundle_css)

        self.assertEqual(bundle_response.status_code, 200)
        self.assertIn("inset: 50% auto auto 50%;", mobile_styles)
        self.assertIn("transform: translate(-50%, -50%);", mobile_styles)
        self.assertTrue(
            any(
                "display: grid;" in rule
                and "flex: 0 0 auto;" in rule
                and "min-height: auto;" in rule
                for rule in maintenance_rules
            )
        )
        self.assertNotIn('class="empty-state empty-state-compact maintenance-empty-state"', dashboard_template)

    def test_mobile_standard_tables_keep_headers_inside_scroll_regions(self):
        project_root = Path(__file__).parents[1]
        template_dir = project_root / "app" / "templates"
        mobile_styles = (project_root / "public" / "static" / "css" / "mobile-app.css").read_text(
            encoding="utf-8"
        )

        for template_name in ("account.html", "admin_users.html", "maintenance.html"):
            with self.subTest(template=template_name):
                template = (template_dir / template_name).read_text(encoding="utf-8")
                self.assertIn('class="table-wrap table-scroll-mobile"', template)

        report_template = (template_dir / "check_report.html").read_text(encoding="utf-8")
        self.assertEqual(report_template.count('class="table-wrap table-scroll-mobile"'), 2)
        self.assertIn(".table-wrap.table-scroll-mobile {", mobile_styles)
        self.assertIn(".table-scroll-mobile .table thead {", mobile_styles)
        self.assertIn(".table-scroll-mobile .table td {", mobile_styles)
        self.assertIn("display: table-header-group !important;", mobile_styles)
        self.assertIn("display: table-cell !important;", mobile_styles)


if __name__ == "__main__":
    unittest.main()
