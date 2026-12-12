import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).parents[1]


class OfflineWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.offline_script = (
            PROJECT_ROOT / "public" / "static" / "JS" / "offline.js"
        ).read_text(encoding="utf-8")
        cls.dashboard_template = (
            PROJECT_ROOT / "app" / "templates" / "dashboard.html"
        ).read_text(encoding="utf-8")

    def test_rejected_check_keeps_form_open_and_shows_server_validation(self):
        submit_online = self.offline_script.split("async function submitOnline()", 1)[
            1
        ].split("async function enqueueSubmission()", 1)[0]

        self.assertIn("showSubmissionError", submit_online)
        self.assertIn("await response.text()", self.offline_script)
        self.assertNotIn("searchParams.set('resume'", submit_online)

    def test_empty_check_drafts_are_not_saved_or_shown_as_work_in_progress(self):
        save_draft = self.offline_script.split("async function saveDraft", 1)[1].split(
            "function queueDraftSave", 1
        )[0]
        refresh_dashboard = self.offline_script.split("async function refreshDashboard", 1)[
            1
        ].split("function makeResumeUrl", 1)[0]

        self.assertIn("if (!meaningful(entries))", save_draft)
        self.assertIn("storage.remove('drafts', activeDraftId)", save_draft)
        self.assertIn("meaningful(draft.fields)", refresh_dashboard)

    def test_refresh_keeps_the_active_draft_id_available_for_restoration(self):
        initialize_form = self.offline_script.split("async function initializeForm()", 1)[
            1
        ].split("async function submitOnline()", 1)[0]

        self.assertIn("currentUrl.searchParams.set('resume', activeDraftId)", initialize_form)
        self.assertIn("storage.get('drafts', activeDraftId)", initialize_form)
        self.assertNotIn("currentUrl.searchParams.delete('resume')", initialize_form)

    def test_mobile_dashboard_refreshes_local_drafts_when_restored(self):
        self.assertIn("window.addEventListener('pageshow'", self.offline_script)
        self.assertIn("document.visibilityState !== 'visible'", self.offline_script)

    def test_mobile_navigation_saves_the_active_draft_before_leaving(self):
        self.assertIn(".mbar a[href], .sidebar a[href]", self.offline_script)
        self.assertIn("saveDraft()", self.offline_script)

    def test_online_photo_submission_is_not_blocked_by_local_storage(self):
        initialize_form = self.offline_script.split("async function initializeForm()", 1)[
            1
        ].split("async function submitOnline()", 1)[0]
        submit_online = self.offline_script.split("async function submitOnline()", 1)[
            1
        ].split("async function enqueueSubmission()", 1)[0]
        initialize = self.offline_script.split("async function init()", 1)[1].split(
            "sessionToggle?.addEventListener", 1
        )[0]

        self.assertIn("if (!form || !userId) return;", initialize_form)
        self.assertNotIn("!storage", submit_online)
        self.assertIn("if (!userId) return;", initialize)

    def test_form_serializers_omit_empty_photo_input_placeholders(self):
        service_worker = (PROJECT_ROOT / "public" / "service-worker.js").read_text(
            encoding="utf-8"
        )
        foreground_serializer = self.offline_script.split(
            "function formDataFromEntries(entries)", 1
        )[1].split("function uploadCheckPhoto", 1)[0]
        worker_serializer = service_worker.split("function makeFormData(entries)", 1)[
            1
        ].split("function successPath", 1)[0]

        for serializer in (foreground_serializer, worker_serializer):
            self.assertIn("entry.value.size === 0", serializer)
            self.assertIn("check_images_camera", serializer)

    def test_submitted_check_draft_is_not_recreated_during_navigation(self):
        submit_online = self.offline_script.split("async function submitOnline()", 1)[
            1
        ].split("async function enqueueSubmission()", 1)[0]
        process_outbox = self.offline_script.split("async function processOutbox()", 1)[
            1
        ].split("async function registerBackgroundSync()", 1)[0]
        pagehide = self.offline_script.split("window.addEventListener('pagehide'", 1)[1].split(
            "async function submitOnline()", 1
        )[0]
        service_worker_message = self.offline_script.split(
            "navigator.serviceWorker.addEventListener('message'", 1
        )[1].split("await registerBackgroundSync()", 1)[0]
        complete_submission = self.offline_script.split(
            "async function completeSubmission(id)", 1
        )[1].split("async function saveDraftNow()", 1)[0]

        self.assertIn("submissionCompleted = true", complete_submission)
        self.assertIn("await completeSubmission(activeDraftId)", submit_online)
        self.assertIn("await completeSubmission(item.id)", process_outbox)
        self.assertIn("if (!submissionCompleted) saveDraft().catch(showStorageError)", pagehide)
        self.assertIn("completeSubmission(message.id)", service_worker_message)
        self.assertIn("if (message.type === 'OUTBOX_SYNCED')", service_worker_message)
        self.assertIn("refreshDashboard().catch(showStorageError)", service_worker_message)

    def test_work_in_progress_list_starts_collapsed_and_can_expand(self):
        self.assertIn('id="check-session-toggle"', self.dashboard_template)
        self.assertIn('aria-controls="check-session-list"', self.dashboard_template)
        self.assertIn("sessionsExpanded", self.offline_script)
        self.assertIn("row.hidden = !sessionsExpanded", self.offline_script)
        self.assertIn("sessionToggle.hidden = drafts.length <= 1", self.offline_script)

    def test_check_navigation_waits_for_draft_save_and_signature_rejection_is_explained(self):
        check_template = (PROJECT_ROOT / "app" / "templates" / "check_form.html").read_text(
            encoding="utf-8"
        )
        signature_script = (
            PROJECT_ROOT / "public" / "static" / "JS" / "signature_pad.js"
        ).read_text(encoding="utf-8")

        self.assertIn("data-save-draft-before-navigation", check_template)
        self.assertIn("saveDraft()", self.offline_script)
        self.assertIn("data-missing-signature-message", check_template)
        self.assertIn("window.HVRToast", signature_script)


if __name__ == "__main__":
    unittest.main()