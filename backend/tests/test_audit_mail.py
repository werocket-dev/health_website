"""Tests du mail de fin d'audit (services/audit_report.py, services/mailer.py), sans réseau.

python -m unittest discover -s tests   (depuis backend/)
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import audit_report, mailer

RECAP = {
    "total_sites": 5,
    "ia_sante": {
        "a_corriger": [{"client": "Boulangerie", "url": "https://a.fr", "pire_capture": "mobile", "pire_score": 12}],
        "a_verifier": [{"client": "Garage", "url": "https://b.fr"}],
        "ok": 2, "sans_score": 0, "erreur_http": 1,
    },
    "http_erreur": [{"client": "Fleuriste", "url": "https://c.fr", "http_status": 500}],
    "plugin_frequency": [
        {"plugin_name": "Forms", "sites_count": 2, "sites": [
            {"url": "https://a.fr", "risk": "CRITIQUE", "is_active": False},
            {"url": "https://b.fr", "risk": "FAIBLE", "is_active": True},
        ]},
    ],
    "wp_versions": [{"client": "Garage", "url": "https://b.fr", "version": "6.7.1"},
                    {"client": "Boulangerie", "url": "https://a.fr", "version": "6.8"}],
    "php_obsolete": [],
    "breakdance_licenses_a_verifier": [],
    "sites_trop_de_themes": [],
    "plugins_inactifs": [{"client": "Boulangerie", "url": "https://a.fr",
                          "plugins": [{"name": "Forms", "path": "forms/forms.php"}]}],
}


class BuildTodosTest(unittest.TestCase):
    def test_ordre_et_contenu_comme_le_tableau_de_bord(self):
        rows = audit_report.build_todos(RECAP, "6.8")
        self.assertEqual([r["title"] for r in rows], [
            "Alerte sécurité : 1 plugin inactif avec une faille critique",
            "1 site semble cassé — score IA à corriger",
            "1 site en erreur HTTP",
            "1 mise à jour critique de plugins",
            "WordPress à mettre à jour",
            "1 site à vérifier — score IA moyen",
            "1 autre mise à jour de plugins",
            "1 plugin inactif sur 1 site",
        ])
        self.assertEqual(rows[1]["detail"], "Boulangerie · page Mobile 12 %")
        self.assertEqual(rows[1]["href"], "/sites?filtre=ia-a-corriger&site=https%3A%2F%2Fa.fr")
        self.assertEqual(rows[4]["detail"], "1 site en 6.7.1 → 6.8")

    def test_sans_version_wordpress_connue_pas_de_ligne_wordpress(self):
        titles = [r["title"] for r in audit_report.build_todos(RECAP, None)]
        self.assertNotIn("WordPress à mettre à jour", titles)

    def test_parc_sain(self):
        subject, html, text = audit_report.render_success(
            {"total_sites": 3, "ia_sante": {"ok": 3}}, "6.8", "2026-12-07 01:00:00", "2026-12-07 03:12:00", None)
        self.assertIn("rien d'urgent", subject)
        self.assertIn("Rien à traiter", html)
        self.assertNotIn("Ouvrir le tableau de bord", html)


class RenderTest(unittest.TestCase):
    def test_objet_et_liens(self):
        subject, html, text = audit_report.render_success(
            RECAP, "6.8", "2026-12-07 01:00:00", "2026-12-07 03:12:00", "https://sante.exemple.fr/")
        self.assertTrue(subject.startswith("Audit du parc : 5 points urgents"))
        self.assertIn("lundi 7 déc.", subject)
        self.assertIn('href="https://sante.exemple.fr/plugins?risque=critique&amp;inactifs=1"', html)
        self.assertIn("Ouvrir le tableau de bord", html)
        self.assertIn("- [Urgent] 1 site en erreur HTTP — Fleuriste (500)", text)

    def test_url_d_exemple_ignoree(self):
        self.assertIsNone(audit_report._dashboard_base("https://..."))
        self.assertIsNone(audit_report._dashboard_base(""))
        self.assertEqual(audit_report._dashboard_base("https://sante.fr/"), "https://sante.fr")

    def test_nom_client_echappe(self):
        recap = {**RECAP, "http_erreur": [{"client": "<script>", "url": "https://x.fr", "http_status": 503}]}
        _, html, _ = audit_report.render_success(recap, None, None, None, None)
        self.assertNotIn("<script>", html)

    def test_echec(self):
        subject, html, text = audit_report.render_failure("PocketBase injoignable", "2026-12-07 01:00:00", None)
        self.assertIn("interrompu", subject)
        self.assertIn("PocketBase injoignable", text)


class MailerTest(unittest.TestCase):
    ENV = {"BREVO_API_KEY": "xkeysib-test", "MAIL_FROM": "sante_site@agence-werocket.fr",
           "MAIL_FROM_NAME": "WeRocket Santé", "MAIL_TO": "a@x.fr, b@x.fr", "MAIL_REPLY_TO": "r@x.fr"}

    def test_non_configure_n_envoie_rien(self):
        with mock.patch.dict(os.environ, {"BREVO_API_KEY": "", "MAIL_TO": ""}), \
                mock.patch.object(mailer.requests, "post") as post:
            self.assertFalse(mailer.send("s", "<p>h</p>"))
            post.assert_not_called()

    def test_payload_brevo(self):
        with mock.patch.dict(os.environ, self.ENV), mock.patch.object(mailer.requests, "post") as post:
            post.return_value = mock.Mock(status_code=201, text="{}")
            self.assertTrue(mailer.send("Objet", "<p>h</p>", "t"))
            kwargs = post.call_args.kwargs
            self.assertEqual(kwargs["headers"]["api-key"], "xkeysib-test")
            self.assertEqual(kwargs["json"]["to"], [{"email": "a@x.fr"}, {"email": "b@x.fr"}])
            self.assertEqual(kwargs["json"]["sender"]["email"], "sante_site@agence-werocket.fr")
            self.assertEqual(kwargs["json"]["replyTo"], {"email": "r@x.fr"})

    def test_refus_brevo_leve(self):
        with mock.patch.dict(os.environ, self.ENV), mock.patch.object(mailer.requests, "post") as post:
            post.return_value = mock.Mock(status_code=401, text='{"code":"unauthorized","message":"Key not found"}')
            with self.assertRaises(mailer.MailError):
                mailer.send("Objet", "<p>h</p>")


if __name__ == "__main__":
    unittest.main()
