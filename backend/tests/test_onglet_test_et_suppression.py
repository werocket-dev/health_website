"""Tests de l'onglet Test (scope), de l'actualisation, de la suppression de plugin et de leurs garde-fous.

python -m unittest discover -s tests   (depuis backend/)
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BACKEND_API_KEY", "test-key")

from services import actions, agent_client, captures, config, eval_sites, ia_verdicts, job_guard, json_store, mailer, operations_log, update_history, url_guard

_ops_tmp = tempfile.TemporaryDirectory()
_ops_patch = mock.patch.object(operations_log, "OPERATIONS_FILE", os.path.join(_ops_tmp.name, "operations.json"))
_history_patch = mock.patch.object(update_history, "HISTORY_FILE", os.path.join(_ops_tmp.name, "plugin_updates_history.json"))


def setUpModule():
    # Les jobs lancés par les tests écrivent leur bilan : jamais dans le vrai journal (data/).
    _ops_patch.start()
    _history_patch.start()


def tearDownModule():
    _ops_patch.stop()
    _history_patch.stop()
    _ops_tmp.cleanup()


def agent_payload(plugins, wp="6.8", php="8.3.0"):
    """Réponse de /status d'un site, au format de l'agent."""
    return {
        "versions": {"wordpress": wp, "php": php, "mysql": "8.0"},
        "theme": {"name": "Zero", "version": "1"},
        "themes": [],
        "licenses": {},
        "plugins": [
            {"name": n, "version": "1.0", "slug": p.split("/")[0], "path": p, "is_active": True,
             "update_available": {"available": False}}
            for n, p in plugins
        ],
    }


class TempFiles(unittest.TestCase):
    """Deux fichiers de résultats temporaires (parc et test) branchés partout où ils sont lus."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parc = os.path.join(self.tmp.name, "results.json")
        self.test = os.path.join(self.tmp.name, "test_results.json")
        self.parc_last = os.path.join(self.tmp.name, "last_audit.json")
        self.test_last = os.path.join(self.tmp.name, "test_last_audit.json")

    def write(self, path, entries):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(entries, f)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)


class ScopeFilesTests(unittest.TestCase):
    def test_parc_et_test_ont_des_fichiers_distincts(self):
        parc, parc_last = config.scope_files("parc")
        test, test_last = config.scope_files("test")
        self.assertEqual(len({parc, parc_last, test, test_last}), 4)
        self.assertTrue(test.endswith("test_results.json"))

    def test_scope_inconnu_refuse(self):
        for scope in ("", "autre", "TEST", "../parc"):
            with self.assertRaises(ValueError):
                config.scope_files(scope)


class MergeTests(unittest.TestCase):
    def test_un_test_remplace_le_precedent(self):
        old = [{"url": "https://a.fr", "client": "A"}, {"url": "https://b.fr", "client": "B"}]
        new = [{"url": "https://c.fr", "client": "C"}]
        merged = json_store.merge_audit_results(old, new, "2000-01-01T00:00:00+00:00", False)
        self.assertEqual([e["url"] for e in merged], ["https://c.fr"])

    def test_un_audit_partiel_du_parc_conserve_les_autres_sites(self):
        old = [{"url": "https://a.fr", "client": "A"}, {"url": "https://b.fr", "client": "B"}]
        new = [{"url": "https://c.fr", "client": "C"}]
        merged = json_store.merge_audit_results(old, new, "2000-01-01T00:00:00+00:00", True)
        self.assertEqual({e["url"] for e in merged}, {"https://a.fr", "https://b.fr", "https://c.fr"})


class PartialAuditTests(unittest.TestCase):
    def test_regle_de_fusion_selon_le_scope(self):
        from audit_engine import is_partial_audit
        sites = [{"Client": "A", "URL": "https://a.fr"}]
        # Parc : audit d'un ou quelques sites, ou limité -> on garde les autres sites
        self.assertTrue(is_partial_audit("parc", sites, None))
        self.assertTrue(is_partial_audit("parc", None, 10))
        # Parc : audit complet -> remplace tout
        self.assertFalse(is_partial_audit("parc", None, None))
        # Test : toujours remplacé, quelle que soit la forme du tirage
        for args in ((sites, None), (None, 5), (None, None)):
            self.assertFalse(is_partial_audit("test", *args))


class UrlGuardTests(TempFiles):
    def setUp(self):
        super().setUp()
        self.write(self.parc, [{"url": "https://a.fr"}])
        self.write(self.test, [{"url": "https://b.fr"}])
        self.patch(url_guard, "RESULTS_FILE", self.parc)
        self.patch(url_guard, "TEST_RESULTS_FILE", self.test)

    def test_un_site_du_test_est_connu(self):
        self.assertEqual(url_guard.known_hosts(), {"a.fr", "b.fr"})

    def test_validation_en_lot_avec_liste_fournie(self):
        known = {"a.fr"}
        with mock.patch.object(url_guard, "_check_public", lambda url: None):
            url_guard.validate_site_url("https://a.fr", known=known)
            with self.assertRaises(url_guard.UrlRejected):
                url_guard.validate_site_url("https://inconnu.fr", known=known)

    def test_fichier_absent_ou_corrompu_refuse_tout(self):
        os.remove(self.test)
        with open(self.parc, "w") as f:
            f.write("{pas du json")
        self.assertEqual(url_guard.known_hosts(), set())


class RefreshTests(TempFiles):
    URL = "https://a.fr"

    def setUp(self):
        super().setUp()
        self.patch(agent_client, "RESULTS_FILE", self.parc)
        self.patch(agent_client, "TEST_RESULTS_FILE", self.test)
        self.agent = {"success": True, "data": agent_payload([("Akismet", "akismet/akismet.php")])}
        self.patch(agent_client, "connect_to_agent", lambda url: self.agent)

    def entry(self, **kw):
        return {"url": self.URL, "client": "A", "plugins_installed": [], **kw}

    def test_le_site_est_rafraichi_dans_les_deux_fichiers(self):
        self.write(self.parc, [self.entry()])
        self.write(self.test, [self.entry()])
        res = agent_client.refresh_site_in_results(self.URL)
        self.assertTrue(res["success"])
        for path in (self.parc, self.test):
            e = self.read(path)[0]
            self.assertEqual([p["path"] for p in e["plugins_installed"]], ["akismet/akismet.php"])
            self.assertEqual(e["wp_version"], "6.8")
            self.assertIn("refreshed_at", e)

    def test_la_relecture_renvoie_l_etat_des_plugins(self):
        self.write(self.parc, [self.entry()])
        res = agent_client.refresh_site_in_results(self.URL)
        self.assertEqual([(p["path"], p["is_active"]) for p in res["plugins_installed"]], [("akismet/akismet.php", True)])

    def test_etat_enregistre_sans_relecture(self):
        plugin = {"name": "Akismet", "path": "akismet/akismet.php", "is_active": True}
        self.write(self.parc, [self.entry(plugins_installed=[dict(plugin)]), {"url": "https://b.fr", "plugins_installed": [dict(plugin)]}])
        self.write(self.test, [self.entry(plugins_installed=[dict(plugin)])])
        self.assertTrue(agent_client.set_plugin_active_in_results(self.URL, "akismet/akismet.php", False))
        self.assertFalse(self.read(self.parc)[0]["plugins_installed"][0]["is_active"])
        self.assertFalse(self.read(self.test)[0]["plugins_installed"][0]["is_active"])
        self.assertTrue(self.read(self.parc)[1]["plugins_installed"][0]["is_active"])  # autre site intact
        self.assertFalse(agent_client.set_plugin_active_in_results(self.URL, "inconnu/inconnu.php", False))

    def test_site_seulement_dans_le_test(self):
        self.write(self.test, [self.entry()])
        self.assertTrue(agent_client.refresh_site_in_results(self.URL)["success"])
        self.assertEqual(len(self.read(self.test)[0]["plugins_installed"]), 1)
        self.assertFalse(os.path.exists(self.parc))

    def test_les_autres_sites_ne_sont_pas_touches(self):
        self.write(self.parc, [self.entry(), {"url": "https://b.fr", "client": "B", "wp_version": "1.0"}])
        agent_client.refresh_site_in_results(self.URL)
        self.assertEqual(self.read(self.parc)[1]["wp_version"], "1.0")

    def test_site_absent_des_deux_fichiers(self):
        self.write(self.parc, [{"url": "https://autre.fr"}])
        res = agent_client.refresh_site_in_results(self.URL)
        self.assertFalse(res["success"])
        self.assertIn("absent", res["error"])

    def test_aucun_fichier(self):
        self.assertFalse(agent_client.refresh_site_in_results(self.URL)["success"])

    def test_un_fichier_illisible_ne_bloque_pas_l_autre(self):
        with open(self.parc, "w") as f:
            f.write("{corrompu")
        self.write(self.test, [self.entry()])
        res = agent_client.refresh_site_in_results(self.URL)
        self.assertTrue(res["success"])
        self.assertEqual(len(self.read(self.test)[0]["plugins_installed"]), 1)

    def test_seul_fichier_illisible_remonte_l_erreur(self):
        with open(self.parc, "w") as f:
            f.write("{corrompu")
        res = agent_client.refresh_site_in_results(self.URL)
        self.assertFalse(res["success"])
        self.assertIn("results.json", res["error"])

    def test_agent_injoignable_ne_modifie_rien(self):
        self.write(self.parc, [self.entry(wp_version="1.0")])
        self.agent = {"success": False, "error": "Délai de connexion dépassé"}
        res = agent_client.refresh_site_in_results(self.URL)
        self.assertFalse(res["success"])
        self.assertEqual(self.read(self.parc)[0]["wp_version"], "1.0")

    def test_la_liste_des_plugins_est_remplacee_pas_cumulee(self):
        self.write(self.parc, [self.entry(plugins_installed=[{"name": "Ancien", "path": "ancien/ancien.php"}])])
        agent_client.refresh_site_in_results(self.URL)
        self.assertEqual([p["path"] for p in self.read(self.parc)[0]["plugins_installed"]], ["akismet/akismet.php"])


class ParseAgentDataTests(unittest.TestCase):
    def test_liste_complete_avec_chemins(self):
        parsed = agent_client.parse_agent_data(agent_payload([("Akismet", "akismet/akismet.php"), ("Hello", "hello.php")]))
        self.assertEqual(
            [(p["name"], p["path"], p["slug"], p["is_active"]) for p in parsed["plugins_installed"]],
            [("Akismet", "akismet/akismet.php", "akismet", True), ("Hello", "hello.php", "hello.php", True)],
        )

    def test_site_sans_plugin(self):
        self.assertEqual(agent_client.parse_agent_data(agent_payload([]))["plugins_installed"], [])


class DeletePluginViaAgentTests(unittest.TestCase):
    """Signature et lecture des réponses de /delete-plugin, /deactivate-plugin et /activate-plugin, sans réseau."""

    class FakeKey:
        def __init__(self):
            self.messages = []

        def sign(self, message):
            self.messages.append(message.decode())
            return mock.Mock(signature=b"\x01" * 64)

    def run_delete(self, response, fn=None):
        key = self.FakeKey()
        session = mock.Mock()
        session.post.return_value = response
        with mock.patch.object(agent_client, "AGENT_AVAILABLE", True), \
             mock.patch.object(agent_client, "_signing_key", key), \
             mock.patch.object(agent_client.requests, "Session", return_value=session), \
             mock.patch.object(agent_client, "_resolve_final_base_url", lambda s, u: "https://a.fr"), \
             mock.patch.object(agent_client.time, "time", lambda: 1700000000):
            result = (fn or agent_client.delete_plugin_via_agent)("https://a.fr", "akismet/akismet.php")
        return result, key, session

    def reply(self, status, body):
        r = mock.Mock(status_code=status)
        r.json.return_value = body
        return r

    def test_le_chemin_du_plugin_est_signe(self):
        result, key, session = self.run_delete(self.reply(200, {"success": True, "message": "Plugin supprimé"}))
        self.assertTrue(result["success"])
        self.assertEqual(key.messages, ["https://a.fr|1700000000|/werocket/v1/delete-plugin|akismet/akismet.php"])
        payload = session.post.call_args.kwargs["json"]
        self.assertEqual(payload["plugin_path"], "akismet/akismet.php")
        self.assertTrue(session.post.call_args.args[0].endswith("/wp-json/werocket/v1/delete-plugin"))

    def test_erreur_metier_de_l_agent(self):
        result, *_ = self.run_delete(self.reply(404, {"code": "plugin_not_found", "message": "Le plugin spécifié est introuvable."}))
        self.assertFalse(result["success"])
        self.assertIn("introuvable", result["error"])

    def test_agent_trop_ancien_sans_la_route(self):
        result, *_ = self.run_delete(self.reply(404, {"code": "rest_no_route", "message": "No route"}))
        self.assertIn("agent WP à mettre à jour", result["error"])

    def test_succes_false_en_200(self):
        result, *_ = self.run_delete(self.reply(200, {"success": False, "message": "La suppression du plugin a échoué."}))
        self.assertFalse(result["success"])

    def test_sans_cle_agent(self):
        with mock.patch.object(agent_client, "AGENT_AVAILABLE", False):
            self.assertFalse(agent_client.delete_plugin_via_agent("https://a.fr", "a/a.php")["success"])

    def test_le_message_signe_change_avec_la_route(self):
        for fn, route in (
            (agent_client.deactivate_plugin_via_agent, "deactivate-plugin"),
            (agent_client.activate_plugin_via_agent, "activate-plugin"),
        ):
            result, key, session = self.run_delete(self.reply(200, {"success": True, "message": "ok"}), fn)
            self.assertTrue(result["success"])
            self.assertEqual(key.messages, [f"https://a.fr|1700000000|/werocket/v1/{route}|akismet/akismet.php"])
            self.assertTrue(session.post.call_args.args[0].endswith(f"/wp-json/werocket/v1/{route}"))
            self.assertEqual(session.post.call_args.kwargs["json"]["plugin_path"], "akismet/akismet.php")

    def test_deja_inactif_est_un_succes(self):
        result, *_ = self.run_delete(self.reply(200, {"success": True, "message": "Plugin déjà inactif"}),
                                     agent_client.deactivate_plugin_via_agent)
        self.assertEqual(result, {"success": True, "message": "Plugin déjà inactif"})

    def test_activation_avec_avertissement(self):
        result, *_ = self.run_delete(
            self.reply(200, {"success": True, "message": "Plugin activé", "warning": "unexpected_output"}),
            agent_client.activate_plugin_via_agent)
        self.assertTrue(result["success"])
        self.assertEqual(result["warning"], "unexpected_output")

    def test_activation_refusee_par_wordpress(self):
        result, *_ = self.run_delete(self.reply(500, {
            "code": "activate_failed", "message": "Version de PHP trop ancienne.",
            "data": {"status": 500, "wp_error_code": "plugin_php_incompatible"},
        }), agent_client.activate_plugin_via_agent)
        self.assertFalse(result["success"])
        self.assertIn("Version de PHP trop ancienne", result["error"])
        self.assertIn("plugin_php_incompatible", result["error"])

    def test_plantage_pendant_l_activation(self):
        crash_html = mock.Mock(status_code=500)
        crash_html.json.side_effect = json.JSONDecodeError("x", "<html>", 0)
        crash_wp = self.reply(500, {"code": "internal_server_error", "message": "<p>Erreur critique</p>"})
        for response in (crash_html, crash_wp):
            result, *_ = self.run_delete(response, agent_client.activate_plugin_via_agent)
            self.assertFalse(result["success"])
            self.assertIn("Erreur PHP fatale", result["error"])
            self.assertNotIn("inactif", result["error"])  # l'état réel n'est pas connu : il est relu ensuite
            # Une 500 prouve que le serveur répond : elle ne doit pas compter comme un blocage.
            self.assertEqual(job_guard.classify_error(result["error"]), "other")

    def test_suppression_en_500_garde_le_message_de_wordpress(self):
        result, *_ = self.run_delete(self.reply(500, {"message": "Impossible de supprimer le dossier : permissions"}))
        self.assertIn("permissions", result["error"])
        self.assertNotIn("PHP fatale", result["error"])

    def test_texte_parasite_avant_le_json(self):
        r = mock.Mock(status_code=200, text='<br /><b>Deprecated</b>: x {"success":true,"message":"Plugin activé","plugin":"a"}')
        r.json.side_effect = json.JSONDecodeError("x", r.text, 0)
        result, *_ = self.run_delete(r, agent_client.activate_plugin_via_agent)
        self.assertEqual(result, {"success": True, "message": "Plugin activé", "warning": "unexpected_output"})

    def test_delai_de_reponse_depasse_n_est_pas_une_panne_de_connexion(self):
        session = mock.Mock()
        session.post.side_effect = agent_client.requests.exceptions.ReadTimeout()
        with mock.patch.object(agent_client, "AGENT_AVAILABLE", True), \
             mock.patch.object(agent_client, "_signing_key", self.FakeKey()), \
             mock.patch.object(agent_client.requests, "Session", return_value=session), \
             mock.patch.object(agent_client, "_resolve_final_base_url", lambda s, u: "https://a.fr"):
            result = agent_client.activate_plugin_via_agent("https://a.fr", "akismet/akismet.php")
        self.assertFalse(result["success"])
        self.assertIn("a pu aboutir", result["error"])
        self.assertEqual(job_guard.classify_error(result["error"]), "other")
        self.assertEqual(session.post.call_args.kwargs["timeout"], (15, 120))

    def test_agent_trop_ancien_indique_la_version(self):
        for fn, version in ((agent_client.deactivate_plugin_via_agent, "3.7.0"),
                            (agent_client.activate_plugin_via_agent, "3.8.0")):
            result, *_ = self.run_delete(self.reply(404, {"code": "rest_no_route", "message": "No route"}), fn)
            self.assertIn("agent WP à mettre à jour", result["error"])
            self.assertIn(version, result["error"])

    def test_plugin_self_remonte_le_message(self):
        result, *_ = self.run_delete(self.reply(400, {"code": "plugin_self", "message": "Impossible de désactiver l'agent."}),
                                     agent_client.deactivate_plugin_via_agent)
        self.assertFalse(result["success"])
        self.assertIn("Impossible de désactiver l'agent", result["error"])


class AutresRoutesAgentTests(unittest.TestCase):
    """Les autres routes de l'agent passent par le même appel signé (_call_agent / _post_signed)."""

    def call(self, fn, response, *args):
        key = DeletePluginViaAgentTests.FakeKey()
        session = mock.Mock()
        if isinstance(response, Exception):
            session.post.side_effect = response
        else:
            session.post.return_value = response
        with mock.patch.object(agent_client, "AGENT_AVAILABLE", True), \
             mock.patch.object(agent_client, "_signing_key", key), \
             mock.patch.object(agent_client.requests, "Session", return_value=session), \
             mock.patch.object(agent_client, "_resolve_final_base_url", lambda s, u: "https://a.fr"), \
             mock.patch.object(agent_client.time, "time", lambda: 1700000000):
            result = fn("https://a.fr", *args)
        return result, key, session

    def reply(self, status, body):
        r = mock.Mock(status_code=status)
        r.json.return_value = body
        return r

    def test_signature_corps_et_delai_par_route(self):
        ok = {"success": True}
        cas = (
            (agent_client.update_plugin_via_agent, ("akismet",), "update-plugin", [], {"plugin_slug": "akismet"}, 45),
            (agent_client.delete_theme_via_agent, ("twentytwenty",), "delete-theme", [], {"theme_slug": "twentytwenty"}, 30),
            (agent_client.activate_license_via_agent, ("CLE",), "activate-license", [], {"license_key": "CLE"}, 30),
            (agent_client.update_core_via_agent, (), "update-core", [], {}, 60),
            (agent_client.install_plugin_zip, ("https://z/x.zip", " ABC "), "install-plugin-zip",
             ["abc", "https://z/x.zip"], {"zip_url": "https://z/x.zip", "sha256": "abc"}, 300),
        )
        for fn, args, route, signed, fields, timeout in cas:
            result, key, session = self.call(fn, self.reply(200, ok), *args)
            self.assertTrue(result["success"], route)
            self.assertEqual(key.messages, ["|".join(["https://a.fr", "1700000000", f"/werocket/v1/{route}", *signed])])
            self.assertEqual(session.post.call_args.args[0], f"https://a.fr/wp-json/werocket/v1/{route}")
            payload = session.post.call_args.kwargs["json"]
            self.assertEqual({k: v for k, v in payload.items() if k not in ("timestamp", "signature")}, fields)
            self.assertEqual(payload["timestamp"], 1700000000)
            self.assertEqual(session.post.call_args.kwargs["timeout"], timeout)

    def test_champs_recopies_de_la_reponse(self):
        result, *_ = self.call(agent_client.update_core_via_agent, self.reply(200, {"success": True, "version": "6.9"}))
        self.assertEqual(result, {"success": True, "message": "WordPress mis à jour", "version": "6.9"})
        result, *_ = self.call(agent_client.install_plugin_zip, self.reply(200, {
            "success": True, "message": "ok", "new_version": "2.8.3", "installed": True}), "https://z/x.zip", "abc")
        self.assertEqual(result["new_version"], "2.8.3")
        self.assertIsNone(result["old_version"])

    def test_licence_refusee_garde_le_statut_relu(self):
        result, *_ = self.call(agent_client.activate_license_via_agent, self.reply(200, {
            "success": False, "message": "Clé refusée", "license": {"status": "invalid"}}), "CLE")
        self.assertEqual(result, {"success": False, "error": "Clé refusée", "license": {"status": "invalid"}})

    def test_route_absente(self):
        html = mock.Mock(status_code=404)
        html.json.side_effect = json.JSONDecodeError("x", "<html>", 0)
        result, *_ = self.call(agent_client.update_core_via_agent, html)
        self.assertIn("Route update-core non disponible", result["error"])
        result, *_ = self.call(agent_client.install_plugin_zip, self.reply(404, {"code": "rest_no_route"}), "u", "s")
        self.assertIn("version 3.5.0 minimum", result["error"])

    def test_refus_403_reste_un_blocage(self):
        for body in ({}, {"code": "invalid_signature", "message": "Signature invalide"}):
            result, *_ = self.call(agent_client.update_plugin_via_agent, self.reply(403, body), "akismet")
            self.assertEqual(job_guard.classify_error(result["error"]), "blocking", body)

    def test_erreur_fatale_et_delai(self):
        result, *_ = self.call(agent_client.update_plugin_via_agent,
                               self.reply(500, {"code": "internal_server_error", "message": "<p>x</p>"}), "akismet")
        self.assertEqual(result["error"], "Erreur PHP fatale pendant la mise à jour (HTTP 500)")
        # Hors actions sur un plugin, un délai dépassé compte toujours comme une panne de connexion.
        result, *_ = self.call(agent_client.update_plugin_via_agent, agent_client.requests.exceptions.ReadTimeout(), "akismet")
        self.assertEqual(job_guard.classify_error(result["error"]), "connection")

    def test_reponse_non_json(self):
        r = mock.Mock(status_code=200, text="<html>maintenance</html>")
        r.json.side_effect = json.JSONDecodeError("x", r.text, 0)
        result, *_ = self.call(agent_client.delete_theme_via_agent, r, "t")
        self.assertEqual(result, {"success": False, "error": "Réponse non-JSON depuis WordPress"})

    def test_status_garde_ses_categories_d_erreur(self):
        """Les textes servent de clés dans stats["agent_erreurs"] de l'audit."""
        html = mock.Mock(status_code=404)
        html.json.side_effect = json.JSONDecodeError("x", "<html>", 0)
        cas = (
            (self.reply(404, {"code": "rest_no_route"}), "404 - Route API non déclarée (Flush Permaliens)"),
            (html, "404 - URL incorrecte ou Plugin inactif"),
            (self.reply(403, {"message": "x"}), "403 - Accès refusé (Clé/Signature)"),
            (self.reply(502, {}), "HTTP 502"),
            (agent_client.requests.exceptions.ConnectTimeout(), "Délai de connexion dépassé (serveur injoignable ou IP bloquée)"),
        )
        for response, error in cas:
            result, *_ = self.call(agent_client.connect_to_agent, response)
            self.assertEqual(result, {"success": False, "method": "Agent", "error": error})
        result, key, session = self.call(agent_client.connect_to_agent, self.reply(200, {"success": True, "plugins": []}))
        self.assertEqual(result, {"success": True, "method": "Agent", "data": {"success": True, "plugins": []}})
        self.assertEqual(key.messages, ["https://a.fr|1700000000|/werocket/v1/status"])
        self.assertEqual(session.post.call_args.kwargs["timeout"], 15)

    def test_long_message_403_garde_le_code_http(self):
        result, *_ = self.call(agent_client.update_plugin_via_agent,
                               self.reply(403, {"code": "waf", "message": "x" * 400}), "akismet")
        self.assertTrue(result["error"].endswith("(HTTP 403)"))
        self.assertEqual(job_guard.classify_error(result["error"]), "blocking")

    def test_status_route_absente_avec_notice_php(self):
        r = mock.Mock(status_code=404, text='<b>Notice</b> {"code":"rest_no_route","message":"No route"}')
        r.json.side_effect = json.JSONDecodeError("x", r.text, 0)
        result, *_ = self.call(agent_client.connect_to_agent, r)
        self.assertEqual(result["error"], "404 - Route API non déclarée (Flush Permaliens)")

    def test_sans_cle_agent(self):
        with mock.patch.object(agent_client, "AGENT_AVAILABLE", False):
            self.assertIsNone(agent_client.connect_to_agent("https://a.fr"))
            self.assertFalse(agent_client.update_core_via_agent("https://a.fr")["success"])


class ApiTests(TempFiles):
    def setUp(self):
        super().setUp()
        import main
        from fastapi.testclient import TestClient
        self.main = main
        main._BACKEND_API_KEY = "test-key"
        self.h = {"X-API-Key": "test-key"}
        self.client = TestClient(main.app)
        main._pz_jobs.clear()
        main._bd_jobs.clear()
        main._audit_progress.update({"status": "idle", "percent": 0, "label": "", "_locked": False})
        self.patch(main, "_BD_PACE_SECONDS", (0, 0))
        # Garde-fou : aucun test ne doit pouvoir lancer un vrai audit (Playwright, agents, PocketBase),
        # même si une validation régresse. Les tests qui veulent observer l'appel le remplacent.
        self.audit_calls = []

        async def no_audit(*args, **kwargs):
            self.audit_calls.append(args)

        self.patch(main, "run_audit", no_audit)
        self.patch(main, "call_pb_worker", lambda *a, **k: (_ for _ in ()).throw(AssertionError("PocketBase appelé par un test")))
        self.patch(main, "RESULTS_FILE", self.parc)
        self.patch(main, "LAST_AUDIT_FILE", self.parc_last)
        self.patch(main, "scope_files", lambda scope: {
            "parc": (self.parc, self.parc_last), "test": (self.test, self.test_last)}[scope] if scope in ("parc", "test")
            else (_ for _ in ()).throw(ValueError(scope)))
        for module in (url_guard, agent_client):
            self.patch(module, "RESULTS_FILE", self.parc)
            self.patch(module, "TEST_RESULTS_FILE", self.test)
        self.patch(url_guard, "_check_public", lambda url: None)
        self.write(self.parc, [
            {"client": "Site A", "url": "https://a.fr", "plugins_installed": [
                {"name": "Akismet", "path": "akismet/akismet.php", "version": "5", "is_active": True},
                {"name": "Hello Dolly", "path": "hello.php", "version": "1", "is_active": False},
                {"name": "Agent", "path": "werocket-agent/werocket-agent.php", "version": "3", "is_active": True},
            ]},
            {"client": "Site B", "url": "https://b.fr", "plugins_installed": [
                {"name": "Akismet", "path": "akismet/akismet.php", "version": "4", "is_active": True},
            ]},
        ])

    def get(self, path, **params):
        return self.client.get(path, headers=self.h, params=params)

    def post(self, path, body):
        return self.client.post(path, json=body, headers=self.h)

    # --- scope : récap, sites, liste installée -------------------------------------------------
    def test_recap_du_test_est_vide_sans_fichier_et_ne_reprend_pas_le_parc(self):
        data = self.get("/api/recap", scope="test").json()
        self.assertEqual(data["total_sites"], 0)
        self.assertIsNone(data["last_audit_finished_at"])
        self.assertEqual(self.get("/api/recap", scope="parc").json()["total_sites"], 2)

    def test_recap_du_test_ne_retombe_pas_sur_le_parc_si_le_fichier_est_corrompu(self):
        with open(self.test, "w") as f:
            f.write("{corrompu")
        self.assertEqual(self.get("/api/recap", scope="test").json()["total_sites"], 0)

    def test_recap_du_test_lit_son_propre_fichier(self):
        self.write(self.test, [{"client": "T", "url": "https://t.fr", "mises_a_jour": "Aucune"}])
        self.write(self.test_last, {"finished_at": "2026-10-22 10:00:00"})
        data = self.get("/api/recap", scope="test").json()
        self.assertEqual(data["total_sites"], 1)
        self.assertEqual(data["last_audit_finished_at"], "2026-10-22 10:00:00")

    def test_le_recap_n_embarque_plus_la_liste_des_plugins(self):
        self.assertNotIn("installed_plugins", self.get("/api/recap").json())

    def test_scope_invalide_refuse_partout(self):
        for path in ("/api/recap", "/api/sites", "/api/plugins/installed"):
            self.assertEqual(self.get(path, scope="nimporte").status_code, 400, path)

    def test_sites_par_scope(self):
        self.write(self.test, [{"client": "T", "url": "https://t.fr"}])
        self.assertEqual([s["url"] for s in self.get("/api/sites", scope="test").json()["sites"]], ["https://t.fr"])
        self.assertEqual(len(self.get("/api/sites").json()["sites"]), 2)

    def test_liste_installee_groupee_triee_et_filtree(self):
        plugins = self.get("/api/plugins/installed").json()["plugins"]
        self.assertEqual([p["plugin_path"] for p in plugins], ["akismet/akismet.php"])  # ni l'agent ni hello.php
        self.assertEqual(plugins[0]["sites_count"], 2)
        self.assertEqual({s["client"]: s["version"] for s in plugins[0]["sites"]}, {"Site A": "5", "Site B": "4"})

    def test_liste_installee_du_test_est_independante(self):
        self.assertEqual(self.get("/api/plugins/installed", scope="test").json()["plugins"], [])

    def test_liste_installee_sans_donnees_anciennes(self):
        self.write(self.parc, [{"client": "Vieux", "url": "https://v.fr"}])  # ancien format, sans plugins_installed
        self.assertEqual(self.get("/api/plugins/installed").json()["plugins"], [])

    def test_authentification_requise(self):
        for method, path, body in (
            ("get", "/api/plugins/installed", None),
            ("get", "/api/jobs/current", None),
            ("post", "/api/plugins/delete", {"plugin_path": "a/a.php", "urls": ["https://a.fr"]}),
            ("post", "/api/plugins/deactivate", {"plugin_path": "a/a.php", "urls": ["https://a.fr"]}),
            ("post", "/api/plugins/activate", {"plugin_path": "a/a.php", "urls": ["https://a.fr"]}),
            ("post", "/api/plugins/refresh", {"scope": "parc"}),
            ("post", "/api/scan", {"scope": "test", "limit": 3}),
        ):
            r = getattr(self.client, method)(path, **({"json": body} if body else {}))
            self.assertEqual(r.status_code, 401, path)

    # --- /api/scan -------------------------------------------------------------------------
    def test_scan_selection_vide_refusee(self):
        r = self.post("/api/scan", {"scope": "test", "urls": []})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.main._audit_progress.get("_locked"))
        self.assertEqual(self.audit_calls, [])  # aucun audit n'a été lancé

    def test_scan_choix_de_sites_reserve_au_test(self):
        self.assertEqual(self.post("/api/scan", {"scope": "parc", "urls": ["https://a.fr"]}).status_code, 400)

    def test_scan_site_inconnu_refuse(self):
        self.assertEqual(self.post("/api/scan", {"scope": "test", "urls": ["https://inconnu.fr"]}).status_code, 400)

    def test_scan_scope_invalide(self):
        self.assertEqual(self.post("/api/scan", {"scope": "x"}).status_code, 400)

    def test_scan_deja_en_cours(self):
        self.main._audit_progress["_locked"] = True
        self.assertEqual(self.post("/api/scan", {"scope": "test", "limit": 3}).status_code, 409)

    def test_scan_envoie_le_scope_et_les_noms_au_moteur(self):
        calls = []

        async def fake_audit(*args, **kwargs):
            calls.append(args)

        with mock.patch.object(self.main, "run_audit", fake_audit):
            r = self.post("/api/scan", {"scope": "test", "urls": ["https://a.fr", "https://a.fr", "https://b.fr"]})
        self.assertEqual(r.status_code, 200, r.text)
        sites_list, _progress, limit, random_sample, scope = calls[0]
        self.assertEqual(scope, "test")
        self.assertEqual([s["URL"] for s in sites_list], ["https://a.fr", "https://b.fr"])  # dédoublonné
        self.assertEqual([s["Client"] for s in sites_list], ["Site A", "Site B"])
        self.assertIsNone(limit)

    def test_scan_tirage_au_hasard(self):
        calls = []

        async def fake_audit(*args, **kwargs):
            calls.append(args)

        with mock.patch.object(self.main, "run_audit", fake_audit):
            r = self.post("/api/scan", {"scope": "test", "limit": 5, "random_sample": True})
        self.assertEqual(r.status_code, 200, r.text)
        sites_list, _progress, limit, random_sample, scope = calls[0]
        self.assertEqual((sites_list, limit, random_sample, scope), (None, 5, True, "test"))

    def test_un_audit_qui_plante_passe_en_erreur_et_libere_le_verrou(self):
        async def boom(*args, **kwargs):
            raise RuntimeError("Executable doesn't exist\nautre ligne")

        with mock.patch.object(self.main, "run_audit", boom):
            asyncio.run(self.main._run_audit_locked(None, self.main._on_progress, None, False, "test"))
        progress = self.get("/api/progress").json()
        self.assertEqual(progress["status"], "error")
        self.assertIn("Executable doesn't exist", progress["label"])
        self.assertNotIn("autre ligne", progress["label"])
        self.assertFalse(self.main._audit_progress["_locked"])

    # --- suppression ---------------------------------------------------------------------
    def test_mise_a_jour_en_echec_mais_plugin_deja_a_jour(self):
        failing = lambda url, slug: {"success": False, "error": "La mise à jour a échoué silencieusement. (HTTP 500)"}
        body = {"url": "https://a.fr", "plugin_slug": "werocket-agent"}
        # Relu : plus de mise à jour en attente (WordPress l'a faite entre-temps) → succès « Déjà à jour ».
        relu = lambda url: {"success": True, "updates_needed": [],
                            "plugins_installed": [{"path": "werocket-agent/werocket-agent.php", "version": "3.8.0"}]}
        with mock.patch.object(self.main, "update_plugin_via_agent", failing), mock.patch.object(self.main, "refresh_site_in_results", relu):
            r = self.post("/api/update-plugin", body)
        self.assertEqual((r.status_code, r.json()["message"], r.json()["already_up_to_date"]), (200, "Déjà à jour (3.8.0)", True))
        # Toujours en attente après relecture : l'erreur de l'agent est renvoyée telle quelle.
        encore = lambda url: {"success": True, "updates_needed": ["werocket-agent||🟡 WeRocket Agent (3.6.0 → 3.8.0)"]}
        with mock.patch.object(self.main, "update_plugin_via_agent", failing), mock.patch.object(self.main, "refresh_site_in_results", encore):
            r = self.post("/api/update-plugin", body)
        self.assertEqual(r.status_code, 400)
        self.assertIn("silencieusement", r.json()["detail"])
        # Plugin introuvable après relecture (slug inconnu, plugin retiré) : pas de faux « Déjà à jour ».
        vide = lambda url: {"success": True, "updates_needed": [], "plugins_installed": []}
        with mock.patch.object(self.main, "update_plugin_via_agent", failing), mock.patch.object(self.main, "refresh_site_in_results", vide):
            self.assertEqual(self.post("/api/update-plugin", body).status_code, 400)
        # Site qui bloque (403) : pas de relecture, une requête de plus aggraverait le risque de bannissement.
        bloque = lambda url, slug: {"success": False, "error": "Accès refusé (HTTP 403)"}
        relectures = []
        with mock.patch.object(self.main, "update_plugin_via_agent", bloque), \
             mock.patch.object(self.main, "refresh_site_in_results", lambda url: relectures.append(url) or relu(url)):
            self.assertEqual(self.post("/api/update-plugin", body).status_code, 400)
        self.assertEqual(relectures, [])

    # --- mise à jour : réactivation du plugin resté désactivé et historique -----------------
    def update_with(self, agent_reply, plugin_after, activate_reply=None, pending=False, others_after=()):
        """Lance /api/update-plugin sur akismet (actif en v5 sur a.fr d'après la dernière lecture)."""
        self.patch(update_history, "HISTORY_FILE", os.path.join(self.tmp.name, "history.json"))
        activations = []
        relu = lambda url: {"success": True,
                            "updates_needed": ["akismet||🟡 Akismet (5 → 6) - MOYEN: x"] if pending else [],
                            "plugins_installed": ([plugin_after] if plugin_after else []) + list(others_after)}

        def activate(url, path):
            activations.append((url, path))
            return activate_reply or {"success": True, "message": "Plugin activé"}

        with mock.patch.object(self.main, "update_plugin_via_agent", lambda url, slug: agent_reply), \
             mock.patch.object(self.main, "refresh_site_in_results", relu), \
             mock.patch.object(self.main, "activate_plugin_via_agent", activate):
            r = self.post("/api/update-plugin", {"url": "https://a.fr", "plugin_slug": "akismet"})
        return r, activations, update_history.read()

    def akismet(self, version="6", is_active=True):
        return {"name": "Akismet", "slug": "akismet", "path": "akismet/akismet.php", "version": version, "is_active": is_active}

    def test_mise_a_jour_normale_sans_reactivation(self):
        r, activations, history = self.update_with({"success": True, "message": "Mise à jour réussie"}, self.akismet())
        self.assertEqual((r.status_code, r.json()["message"]), (200, "Mise à jour réussie"))
        self.assertEqual(activations, [])
        self.assertEqual(len(history), 1)
        h = history[0]
        self.assertEqual((h["url"], h["plugin_slug"], h["status"], h["old_version"], h["new_version"], h["was_active"],
                          h["is_active"], h["reactivated"]), ("https://a.fr", "akismet", "updated", "5", "6", True, True, []))

    def test_plugin_reste_desactive_apres_mise_a_jour_est_reactive(self):
        r, activations, history = self.update_with({"success": True, "message": "Mise à jour réussie"},
                                                   self.akismet(is_active=False))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("réactivé", r.json()["message"])
        self.assertEqual(activations, [("https://a.fr", "akismet/akismet.php")])
        self.assertEqual((history[0]["reactivated"], history[0]["is_active"]), (["Akismet"], True))
        # L'état réactivé est enregistré dans les résultats (pas de deuxième relecture du site).
        akismet = next(p for p in self.read(self.parc)[0]["plugins_installed"] if p["path"] == "akismet/akismet.php")
        self.assertTrue(akismet["is_active"])

    def test_echec_de_mise_a_jour_plugin_reste_desactive_est_reactive(self):
        r, activations, history = self.update_with({"success": False, "error": "Le dossier n'a pas pu être copié. (HTTP 500)"},
                                                   self.akismet(version="5", is_active=False), pending=True)
        self.assertEqual(r.status_code, 400)
        self.assertIn("pas pu être copié", r.json()["detail"])
        self.assertIn("réactivé", r.json()["detail"])
        self.assertEqual(len(activations), 1)
        self.assertEqual((history[0]["status"], history[0]["reactivated"]), ("error", ["Akismet"]))

    def test_reactivation_echouee_est_une_erreur_meme_si_la_mise_a_jour_a_reussi(self):
        r, _, history = self.update_with({"success": True, "message": "Mise à jour réussie"}, self.akismet(is_active=False),
                                         activate_reply={"success": False, "error": "Erreur fatale PHP (HTTP 500)"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("DÉSACTIVÉ", r.json()["detail"])
        self.assertIn("Erreur fatale PHP", r.json()["detail"])
        self.assertEqual((history[0]["status"], history[0]["reactivated"], history[0]["is_active"], history[0]["still_inactive"]),
                         ("error", [], False, ["Akismet"]))

    def test_extensions_eteintes_pendant_la_mise_a_jour_sont_rallumees_apres_le_plugin(self):
        entries = self.read(self.parc)
        entries[0]["plugins_installed"] += [
            {"name": "WC Stripe", "path": "wc-stripe/wc-stripe.php", "version": "1", "is_active": True},
            {"name": "WC Vieux", "path": "wc-vieux/wc-vieux.php", "version": "1", "is_active": False},
        ]
        self.write(self.parc, entries)
        others = [{"name": "WC Stripe", "path": "wc-stripe/wc-stripe.php", "version": "1", "is_active": False},
                  {"name": "WC Vieux", "path": "wc-vieux/wc-vieux.php", "version": "1", "is_active": False},
                  {"name": "Hello Dolly", "path": "hello.php", "version": "1", "is_active": False}]
        r, activations, history = self.update_with({"success": True, "message": "Mise à jour réussie"},
                                                   self.akismet(is_active=False), others_after=others)
        self.assertEqual(r.status_code, 200, r.text)
        # Le plugin mis à jour d'abord, puis l'extension ; jamais un plugin qui était déjà inactif.
        self.assertEqual([p for _, p in activations], ["akismet/akismet.php", "wc-stripe/wc-stripe.php"])
        self.assertIn("Akismet, WC Stripe", r.json()["message"])
        self.assertEqual(history[0]["reactivated"], ["Akismet", "WC Stripe"])

    def test_plugin_inactif_avant_n_est_jamais_active(self):
        entries = self.read(self.parc)
        entries[0]["plugins_installed"][0]["is_active"] = False
        self.write(self.parc, entries)
        r, activations, history = self.update_with({"success": True, "message": "Mise à jour réussie"},
                                                   self.akismet(is_active=False))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(activations, [])
        self.assertEqual((history[0]["was_active"], history[0]["is_active"]), (False, False))

    def test_historique_filtre_par_jour_et_plugin(self):
        path = os.path.join(self.tmp.name, "h.json")
        self.write(path, [
            {"at": "2026-12-05 09:00:00", "url": "https://a.fr", "plugin_slug": "woocommerce"},
            {"at": "2026-12-04 15:00:00", "url": "https://b.fr", "plugin_slug": "woocommerce"},
            {"at": "2026-12-04 10:00:00", "url": "https://a.fr", "plugin_slug": "akismet"},
            {"at": "2026-12-03 10:00:00", "url": "https://a.fr", "plugin_slug": "woocommerce"},
        ])
        self.patch(update_history, "HISTORY_FILE", path)
        r = self.get("/api/plugins/update-history", since="2026-12-04", until="2026-12-04")
        self.assertEqual([e["at"] for e in r.json()["updates"]], ["2026-12-04 15:00:00", "2026-12-04 10:00:00"])
        r = self.get("/api/plugins/update-history", plugin="woocommerce", limit=2)
        self.assertEqual([e["at"][:10] for e in r.json()["updates"]], ["2026-12-05", "2026-12-04"])
        self.assertEqual(self.get("/api/plugins/update-history", since="04/12").status_code, 400)

    def test_suppression_validations(self):
        ok = {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr"]}
        for path, body, expected in ((p, b, e) for p in ("/api/plugins/delete", "/api/plugins/deactivate", "/api/plugins/activate") for b, e in (
            ({**ok, "plugin_path": "werocket-agent/werocket-agent.php"}, 400),
            ({**ok, "plugin_path": "../etc/passwd"}, 400),
            ({**ok, "plugin_path": "hello.php"}, 400),
            ({**ok, "plugin_path": "a/b/c.php"}, 400),
            ({**ok, "urls": []}, 400),
            ({**ok, "urls": ["https://inconnu.fr"]}, 400),
            ({**ok, "scope": "x"}, 400),
        )):
            self.assertEqual(self.post(path, body).status_code, expected, (path, body))

    def test_activation_et_desactivation_demarrent_un_job(self):
        for path, kind in (("/api/plugins/deactivate", "deactivate"), ("/api/plugins/activate", "activate")):
            self.main._pz_jobs.clear()
            r = self.post(path, {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr", "https://a.fr"]})
            self.assertEqual(r.status_code, 200, r.text)
            job = self.main._pz_jobs[r.json()["job_id"]]
            self.assertEqual((job["kind"], job["slug"], list(job["sites"])), (kind, "akismet/akismet.php", ["https://a.fr"]))

    def test_suppression_demarre_un_job(self):
        self.write(self.test, self.read(self.parc))  # le site fait aussi partie de l'échantillon
        r = self.post("/api/plugins/delete", {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr", "https://a.fr"],
                                              "scope": "test"})
        self.assertEqual(r.status_code, 200, r.text)
        job = self.main._pz_jobs[r.json()["job_id"]]
        self.assertEqual(list(job["sites"]), ["https://a.fr"])  # dédoublonné
        # Le périmètre et le nom lisible vont au journal des opérations (badge TEST, « Suppression d'Akismet »).
        self.assertEqual((job["scope"], job["title"]), ("test", "Akismet"))

    # --- actualisation ---------------------------------------------------------------------
    def test_actualisation_sans_site(self):
        os.remove(self.parc)
        self.assertEqual(self.post("/api/plugins/refresh", {"scope": "parc"}).status_code, 400)
        self.assertEqual(self.post("/api/plugins/refresh", {"scope": "test"}).status_code, 400)

    def test_actualisation_scope_invalide(self):
        self.assertEqual(self.post("/api/plugins/refresh", {"scope": "x"}).status_code, 400)

    def test_actualisation_cible_les_sites_du_bon_scope(self):
        self.write(self.test, [{"client": "T", "url": "https://t.fr"}])
        r = self.post("/api/plugins/refresh", {"scope": "test"})
        self.assertEqual(list(self.main._pz_jobs[r.json()["job_id"]]["sites"]), ["https://t.fr"])

    # --- un seul job à la fois, et jamais pendant un audit --------------------------------------
    def test_pas_de_job_pendant_un_audit(self):
        self.main._audit_progress["_locked"] = True
        for path, body in (
            ("/api/plugins/delete", {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr"]}),
            ("/api/plugins/refresh", {"scope": "parc"}),
        ):
            r = self.post(path, body)
            self.assertEqual(r.status_code, 409, path)
            self.assertIn("audit", r.json()["detail"])

    def test_pas_de_deuxieme_job(self):
        self.main._pz_jobs["en-cours"] = {"finished": False, "aborted_reason": None, "slug": "x", "sites": {}}
        r = self.post("/api/plugins/refresh", {"scope": "parc"})
        self.assertEqual(r.status_code, 409)
        self.main._pz_jobs["en-cours"]["finished"] = True
        self.assertEqual(self.post("/api/plugins/refresh", {"scope": "parc"}).status_code, 200)

    def test_pas_de_job_pendant_une_installation_breakdance(self):
        self.main._bd_jobs["bd"] = {"finished": False, "aborted_reason": None, "sites": {}}
        self.assertEqual(self.post("/api/plugins/refresh", {"scope": "parc"}).status_code, 409)

    # --- reprise du suivi après un changement de page ----------------------------------------
    def test_aucun_job_en_cours(self):
        self.assertEqual(self.get("/api/jobs/current").json(), {"job_id": None, "kind": None})

    def test_chaque_job_porte_son_type(self):
        # (Le client de test ferme sa boucle après chaque requête et annule la tâche : on lit donc
        # le job créé, pas /api/jobs/current, qui le verrait déjà terminé.)
        self.write(self.parc, [{"client": "A", "url": "https://a.fr"}])
        with mock.patch.object(self.main.plugin_zip, "get_meta", lambda slug: {"sha256": "a" * 64, "version": "1"}), \
             mock.patch.object(self.main.plugin_zip, "build_download_url", lambda slug, sha: "https://backend.test/dl/x"):
            for path, body, kind in (
                ("/api/plugins/refresh", {"scope": "parc"}, "refresh"),
                ("/api/plugins/delete", {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr"]}, "delete"),
                ("/api/plugins/deactivate", {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr"]}, "deactivate"),
                ("/api/plugins/activate", {"plugin_path": "akismet/akismet.php", "urls": ["https://a.fr"]}, "activate"),
                ("/api/plugins/install", {"slug": "mon-plugin", "urls": ["https://a.fr"]}, "install"),
            ):
                self.main._pz_jobs.clear()
                job_id = self.post(path, body).json()["job_id"]
                self.assertEqual(self.main._pz_jobs[job_id]["kind"], kind, path)

    def test_le_job_en_cours_est_retrouve_avec_son_type(self):
        for kind in ("install", "delete", "deactivate", "activate", "refresh"):
            self.main._pz_jobs.clear()
            self.main._pz_jobs["j"] = {"finished": False, "aborted_reason": None, "kind": kind, "slug": "x", "sites": {}}
            self.assertEqual(self.get("/api/jobs/current").json(), {"job_id": "j", "kind": kind})

    def test_un_job_termine_n_est_plus_propose(self):
        self.main._pz_jobs["j"] = {"finished": True, "aborted_reason": None, "kind": "refresh", "sites": {}}
        self.assertIsNone(self.get("/api/jobs/current").json()["job_id"])

    def test_job_breakdance_retrouve(self):
        self.main._bd_jobs["bd"] = {"finished": False, "aborted_reason": None, "kind": "breakdance", "sites": {}}
        self.assertEqual(self.get("/api/jobs/current").json(), {"job_id": "bd", "kind": "breakdance"})

    def test_le_plus_recent_des_jobs_en_cours_est_choisi(self):
        self.main._pz_jobs["ancien"] = {"finished": False, "aborted_reason": None, "kind": "refresh", "sites": {}}
        self.main._pz_jobs["recent"] = {"finished": False, "aborted_reason": None, "kind": "delete", "sites": {}}
        self.assertEqual(self.get("/api/jobs/current").json()["job_id"], "recent")

    def test_route_job_courant_distincte_de_celle_d_un_job(self):
        # /api/jobs/current ne doit jamais être lue comme un job_id de /api/plugins/jobs/{job_id}
        self.assertEqual(self.get("/api/plugins/jobs/current").status_code, 404)

    def test_suivi_d_un_job_inconnu(self):
        self.assertEqual(self.get("/api/plugins/jobs/nimporte").status_code, 404)


class ResultsScopeTests(TempFiles):
    """Pages Sites et tableau de bord suivent le sélecteur Parc / Test : /api/sites/overview et /api/recap
    lisent le bon fichier, sans repli sur PocketBase pour l'échantillon."""

    def setUp(self):
        super().setUp()
        import main
        from fastapi.testclient import TestClient
        main._BACKEND_API_KEY = "test-key"
        self.h = {"X-API-Key": "test-key"}
        self.client = TestClient(main.app)
        self.patch(main, "call_pb_worker", lambda *a, **k: (_ for _ in ()).throw(AssertionError("PocketBase appelé")))
        self.patch(main, "RESULTS_FILE", self.parc)
        self.patch(main, "scope_files", lambda scope: {
            "parc": (self.parc, self.parc_last), "test": (self.test, self.test_last)}[scope] if scope in ("parc", "test")
            else (_ for _ in ()).throw(ValueError(scope)))

    def get(self, path, **params):
        return self.client.get(path, params=params, headers=self.h)

    def test_scope_test_lit_l_echantillon(self):
        self.write(self.parc, [{"url": "https://a.fr", "client": "A", "ia_status": "OK"}])
        self.write(self.test, [{"url": "https://b.fr", "client": "B", "ia_status": "ALERTE"}])
        self.assertEqual([s["url"] for s in self.get("/api/sites/overview").json()["sites"]], ["https://a.fr"])
        self.assertEqual([s["url"] for s in self.get("/api/sites/overview", scope="test").json()["sites"]], ["https://b.fr"])
        self.assertEqual(self.get("/api/recap", scope="test").json()["total_sites"], 1)
        self.assertEqual(self.get("/api/recap").json()["total_sites"], 1)

    def test_scope_test_vide_sans_repli_sur_pocketbase(self):
        # call_pb_worker lève une erreur dans ApiTests : un repli ferait échouer le test.
        self.assertEqual(self.get("/api/sites/overview", scope="test").json()["sites"], [])
        self.assertEqual(self.get("/api/recap", scope="test").json()["total_sites"], 0)

    def test_scope_invalide(self):
        for path in ("/api/sites/overview", "/api/recap", "/api/operations"):
            self.assertEqual(self.get(path, scope="x").status_code, 400, path)


class IaSanteTests(unittest.TestCase):
    """Règle IA unique : pire score des 3 captures, > 70 OK, > 50 à vérifier, sinon à corriger."""

    def setUp(self):
        import main
        self.main = main

    def site(self, url, accueil=None, contact=None, mobile=None, **extra):
        d = {"client": url, "url": url, **extra}
        for key, score in (("", accueil), ("_contact", contact), ("_mobile", mobile)):
            if score is not None:
                d[f"ia_status{key}"], d[f"ia_score{key}"] = "OK", score
        return d

    def test_classement_sur_le_pire_score(self):
        sante = self.main._compute_ia_sante([
            self.site("ok", 95, 90, 71),
            self.site("verif", 95, 70, 80),
            self.site("corrige", 90, 51, 12),
            self.site("limite", 50),
            self.site("sans"),
            self.site("erreur", 90, 90, 90, ia_status_mobile="ERREUR"),
            self.site("http", 10, http_status=503),
            self.site("maintenance", 95, 90, 13, maintenance_bloquee=True),
        ])
        self.assertEqual(sante["ok"], 2)  # « ok » et « erreur » (capture en échec ignorée)
        self.assertEqual([s["url"] for s in sante["a_verifier"]], ["verif"])
        self.assertEqual([s["url"] for s in sante["a_corriger"]], ["corrige", "limite"])
        self.assertEqual((sante["a_corriger"][0]["pire_capture"], sante["a_corriger"][0]["pire_score"]), ("mobile", 12))
        self.assertEqual((sante["sans_score"], sante["erreur_http"]), (1, 2))

    def test_mises_a_jour_avec_version_et_etat_du_plugin(self):
        recap = self.main._compute_recap_from_results([
            {"client": "A", "url": "a", "mises_a_jour": "woocommerce||🔴 WooCommerce (11.3.1 → 11.4.0) - CRITIQUE: faille",
             "plugins_installed": [{"path": "woocommerce/woocommerce.php", "name": "WooCommerce", "is_active": False}]},
            # Site lu par scraping : pas de liste de plugins, état inconnu.
            {"client": "B", "url": "b", "mises_a_jour": "woocommerce||🔴 WooCommerce (10.0 → 11.4.0) - CRITIQUE: faille"},
        ])
        a, b = recap["plugin_frequency"][0]["sites"]
        self.assertEqual(recap["plugins_inactifs"], [{"client": "A", "url": "a", "plugins": [
            {"name": "WooCommerce", "path": "woocommerce/woocommerce.php", "version": None}]}])
        # Rapprochement par le slug déclaré par l'agent, même si le dossier diffère ; un plugin d'un seul
        # fichier (non supprimable depuis l'interface) n'a pas de chemin et n'est pas listé.
        recap = self.main._compute_recap_from_results([{"client": "C", "url": "c",
            "mises_a_jour": "foo-pro||🔴 Foo (1 → 2) - CRITIQUE: x, hello||🟡 Hello (1 → 2) - MOYEN: y",
            "plugins_installed": [{"slug": "foo-pro", "path": "foo-premium/foo.php", "name": "Foo", "is_active": False},
                                  {"slug": "hello", "path": "hello.php", "name": "Hello", "is_active": False}]}])
        sites = {p["plugin_slug"]: p["sites"][0] for p in recap["plugin_frequency"]}
        self.assertEqual((sites["foo-pro"]["is_active"], sites["foo-pro"]["plugin_path"]), (False, "foo-premium/foo.php"))
        self.assertEqual((sites["hello"]["is_active"], sites["hello"]["plugin_path"]), (False, None))
        self.assertEqual([p["path"] for p in recap["plugins_inactifs"][0]["plugins"]], ["foo-premium/foo.php"])
        self.assertEqual((a["versions"], a["is_active"], a["plugin_path"]), ("11.3.1 → 11.4.0", False, "woocommerce/woocommerce.php"))
        self.assertEqual((b["versions"], b["is_active"], b["plugin_path"]), ("10.0 → 11.4.0", None, None))

    def test_themes_inutilises(self):
        theme = lambda slug, **kw: {"slug": slug, "name": slug, "version": "1", "is_active": False, "is_parent_of_active": False, **kw}
        recap = self.main._compute_recap_from_results([
            # 3 thèmes dont 2 inutilisés : signalé, même sans dépasser 3 thèmes.
            {"client": "A", "url": "a", "themes": [theme("enfant", is_active=True), theme("t1"), theme("t2")]},
            # Thème enfant actif et son parent : rien à supprimer.
            {"client": "B", "url": "b", "themes": [theme("enfant", is_active=True), theme("parent", is_parent_of_active=True)]},
            {"client": "C", "url": "c", "themes": [theme("actif", is_active=True), theme("t1")]},
        ])
        self.assertEqual([s["client"] for s in recap["sites_trop_de_themes"]], ["A", "C"])  # le plus à nettoyer d'abord

    def test_le_recap_expose_la_sante_et_les_versions_wordpress(self):
        recap = self.main._compute_recap_from_results([
            self.site("a", 30, wp_version="6.8.1"),
            self.site("b", 90, wp_version="N/A (Scraping)"),
        ])
        self.assertEqual(len(recap["ia_sante"]["a_corriger"]), 1)
        # Version inconnue (scraping) : pas dans la liste comparée à la dernière version publiée.
        self.assertEqual([s["version"] for s in recap["wp_versions"]], ["6.8.1"])


class MaintenanceWordPressTests(unittest.TestCase):
    """La page « Briefly unavailable » de WordPress dure environ une minute : l'audit recharge la
    page au lieu de la photographier, et signale le site s'il y reste bloqué."""

    MAINTENANCE = "<html><body>Briefly unavailable for scheduled maintenance. Check back in a minute.</body></html>"

    class FakePage:
        def __init__(self, contents):
            self.contents = list(contents)
            self.gotos = 0
            self.waited_ms = 0

        async def goto(self, url, wait_until=None, timeout=None):
            self.gotos += 1
            return mock.Mock(status=503 if "Briefly" in self.contents[0] else 200)

        async def wait_for_timeout(self, ms):
            self.waited_ms += ms

        async def content(self):
            return self.contents.pop(0) if len(self.contents) > 1 else self.contents[0]

    def open_page(self, page, maintenance):
        from audit_engine import _open_page
        return asyncio.run(_open_page(page, "https://exemple.fr", 1000, 4000, maintenance))

    def test_detection_anglais_et_francais(self):
        from services.capture_settings import is_wp_maintenance
        self.assertTrue(is_wp_maintenance(self.MAINTENANCE))
        self.assertTrue(is_wp_maintenance("<p>Momentanément indisponible pour cause de maintenance programmée.</p>"))
        self.assertFalse(is_wp_maintenance("<p>Site en maintenance le lundi</p>"))
        self.assertFalse(is_wp_maintenance(None))

    def test_recharge_jusqua_la_fin_de_la_maintenance(self):
        page = self.FakePage([self.MAINTENANCE, self.MAINTENANCE, "<html>le site</html>"])
        maintenance = {"bloquee": False}
        response = self.open_page(page, maintenance)
        self.assertEqual((page.gotos, response.status, maintenance["bloquee"]), (3, 200, False))

    def test_bloque_apres_l_attente_et_pages_suivantes_sans_attente(self):
        from services import capture_settings as cs
        page = self.FakePage([self.MAINTENANCE])
        maintenance = {"bloquee": False}
        self.open_page(page, maintenance)
        self.assertTrue(maintenance["bloquee"])
        self.assertEqual(page.gotos, 1 + cs.MAINTENANCE_MAX_WAIT_MS // cs.MAINTENANCE_RETRY_MS)
        suivante = self.FakePage([self.MAINTENANCE])
        self.open_page(suivante, maintenance)
        self.assertEqual(suivante.gotos, 1)

    def test_site_normal_un_seul_chargement(self):
        page = self.FakePage(["<html>le site</html>"])
        maintenance = {"bloquee": False}
        self.open_page(page, maintenance)
        self.assertEqual((page.gotos, page.waited_ms, maintenance["bloquee"]), (1, 4000, False))


class OperationsLogTests(TempFiles):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp.name, "operations.json")
        self.patch(operations_log, "OPERATIONS_FILE", self.path)

    def test_journal_plus_recent_d_abord_et_borne(self):
        self.patch(operations_log, "MAX_ENTRIES", 3)
        for i in range(5):
            operations_log.record("refresh", started_at=None, detail=str(i))
        self.assertEqual([e["detail"] for e in operations_log.read(10)], ["4", "3", "2"])
        self.assertEqual(len(operations_log.read(2)), 2)

    def test_journal_illisible(self):
        with open(self.path, "w") as f:
            f.write("pas du json")
        self.assertEqual(operations_log.read(), [])
        operations_log.record("audit", started_at=None)  # repart d'un journal vide, sans lever
        self.assertEqual([e["kind"] for e in operations_log.read()], ["audit"])

    def test_bilan_par_site(self):
        counts = operations_log.summarize_sites({
            "a": {"status": "done"}, "b": {"status": "error"}, "c": {"status": "skipped"}, "d": {"status": "installed"}})
        self.assertEqual(counts, {"total": 4, "ok": 2, "errors": 1, "skipped": 1})

    def test_un_job_termine_et_un_audit_sont_journalises(self):
        import main
        self.patch(main, "_BD_PACE_SECONDS", (0, 0))
        self.patch(main.job_guard, "resolve_ip", lambda url: "10.0.0.1")
        main._pz_jobs["j"] = {"finished": False, "aborted_reason": None, "kind": "delete", "slug": "akismet/akismet.php",
                              "started_at": "2026-01-01 10:00:00", "sites": {"https://a.fr": {"status": "pending"}}}
        asyncio.run(main._run_site_job("j", ["https://a.fr"], lambda url, state: {"success": True}, "test", False))

        async def boom(*args):
            raise RuntimeError("panne")

        main._audit_progress["_locked"] = True
        with mock.patch.object(main, "run_audit", boom):
            asyncio.run(main._run_audit_locked(None, main._on_progress, 5, True, "test"))
        audit, job = operations_log.read()
        self.assertEqual((audit["kind"], audit["status"], audit["scope"], audit["detail"]), ("audit", "error", "test", "panne"))
        self.assertEqual((job["kind"], job["detail"], job["ok"], job["started_at"]),
                         ("delete", "akismet/akismet.php", 1, "2026-01-01 10:00:00"))

        from fastapi.testclient import TestClient
        main._BACKEND_API_KEY = "test-key"
        client = TestClient(main.app)
        r = client.get("/api/operations", params={"limit": 1}, headers={"X-API-Key": "test-key"})
        self.assertEqual([e["kind"] for e in r.json()["operations"]], ["audit"])
        self.assertIsNone(r.json()["last_read_at"])  # l'audit a échoué, la suppression n'est pas une lecture
        main._pz_jobs.clear()

        # Dernière lecture : relecture ou audit réussi, du bon périmètre seulement.
        operations_log.record("refresh", started_at=None, scope="test")
        operations_log.record("audit", started_at=None, scope="parc")
        operations_log.record("install", started_at=None)
        ops = operations_log.read(3)
        last = lambda scope: client.get("/api/operations", params={"scope": scope}, headers={"X-API-Key": "test-key"}).json()["last_read_at"]
        self.assertEqual(last("parc"), ops[1]["finished_at"])
        self.assertEqual(last("test"), ops[2]["finished_at"])
        self.assertEqual(client.get("/api/operations", params={"scope": "x"}, headers={"X-API-Key": "test-key"}).status_code, 400)

    def test_nom_lisible_du_plugin(self):
        import main
        self.write(self.parc, [{"url": "https://a.fr", "plugins_installed": [{"path": "metricool/metricool.php", "name": "Metricool"}]}])
        self.patch(main, "scope_files", lambda scope: (self.parc if scope == "parc" else self.test, self.parc_last))
        self.assertEqual(main._plugin_display_name("metricool/metricool.php", "parc"), "Metricool")
        self.assertEqual(main._plugin_display_name("inconnu/inconnu.php", "parc"), "inconnu")
        # Cherché dans le périmètre de la demande seulement.
        self.assertEqual(main._plugin_display_name("metricool/metricool.php", "test"), "metricool")


class SitesPageTests(TempFiles):
    """Page Sites : vue d'ensemble, captures servies depuis les résultats, verdicts sur les alertes IA."""

    SITE = {
        "client": "Mon Site", "url": "https://a.fr",
        "ia_status": "OK", "ia_score": 92, "ia_status_contact": "ALERTE", "ia_score_contact": 31,
        "ia_status_mobile": "N/A", "ia_score_mobile": 0,
        "php_version": "7.4.3", "licenses": {"breakdance": {"valid": None}},
        "mises_a_jour": "akismet||🔴 Akismet (5.0 → 5.3) - CRITIQUE: faille XSS", "updates_count": 1,
    }

    def setUp(self):
        super().setUp()
        import main
        from fastapi.testclient import TestClient
        main._BACKEND_API_KEY = "test-key"
        self.h = {"X-API-Key": "test-key"}
        self.client = TestClient(main.app)
        self.patch(main, "RESULTS_FILE", self.parc)
        self.patch(main, "scope_files", lambda scope: {
            "parc": (self.parc, self.parc_last), "test": (self.test, self.test_last)}[scope] if scope in ("parc", "test")
            else (_ for _ in ()).throw(ValueError(scope)))
        self.shots = os.path.join(self.tmp.name, "shots")
        self.patch(captures, "SCREENSHOT_DIR", self.shots)
        self.labels = os.path.join(self.tmp.name, "labels")
        self.patch(ia_verdicts, "LABELS_DIR", self.labels)
        self.patch(ia_verdicts, "VERDICTS_FILE", os.path.join(self.tmp.name, "verdicts.json"))
        self.patch(ia_verdicts, "ARCHIVE_FILE", os.path.join(self.tmp.name, "verdicts_archive.json"))
        self.patch(actions, "ACTIONS_FILE", os.path.join(self.tmp.name, "actions.json"))
        self.write(self.parc, [self.SITE])
        self.write(self.test, [self.SITE])
        for capture in ("accueil", "contact", "mobile"):
            self.shoot("https://a.fr", capture, "parc", b"parc")

    def shoot(self, url, capture, scope, content):
        """Écrit une capture comme le fait l'audit."""
        with open(captures.new_capture_path(url, capture, scope), "wb") as f:
            f.write(b"\x89PNG " + content)

    def get_capture(self, capture, scope="parc", url="https://a.fr"):
        return self.client.get(f"/api/captures/{capture}", params={"url": url, "scope": scope}, headers=self.h)

    def overview(self, scope="parc"):
        return self.client.get("/api/sites/overview", params={"scope": scope}, headers=self.h).json()["sites"][0]

    def post(self, verdict, scope="parc"):
        return self.client.post("/api/ia-verdicts", json={"url": "https://a.fr", "verdict": verdict, "scope": scope}, headers=self.h)

    def test_noms_de_fichier_tires_de_l_adresse(self):
        self.assertEqual(captures.file_stem("https://www.Exemple.fr/"), "exemple.fr")
        self.assertEqual(captures.file_stem("https://exemple.fr/boutique/fr"), "exemple.fr_boutique-fr")
        self.assertEqual(captures.capture_filename("exemple.fr", "contact"), "exemple.fr_contact.png")
        self.assertTrue(captures.new_capture_path("https://a.fr", "mobile", "test").endswith(os.path.join("test", "a.fr_mobile.png")))

    def test_vue_d_ensemble(self):
        r = self.client.get("/api/sites/overview", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        site = r.json()["sites"][0]
        self.assertEqual(site["ia"], {"classe": "a_corriger", "scores": {"accueil": 92, "contact": 31},
                                      "pire_capture": "contact", "pire_score": 31})
        # La capture mobile existe sur le disque mais n'a pas été faite à ce dernier audit : pas proposée.
        self.assertEqual(sorted(site["captures"]), ["accueil", "contact"])
        self.assertEqual((site["captures"]["accueil"]["classe"], site["captures"]["contact"]["classe"]), ("ok", "a_corriger"))
        self.assertTrue(site["php_obsolete"] and site["licence_a_verifier"] and site["maj_critique"])
        self.assertEqual(site["updates"][0], {"slug": "akismet", "name": "Akismet", "risk": "CRITIQUE",
                                              "versions": "5.0 → 5.3", "message": "faille XSS", "updatable": True,
                                              "is_active": None, "plugin_path": None})  # site sans liste de plugins
        self.assertIsNone(site["verdict"])

    def test_capture_servie_depuis_les_resultats(self):
        r = self.get_capture("contact")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))
        self.assertEqual(r.content, b"\x89PNG parc")
        self.assertEqual(self.get_capture("contact", url="https://inconnu.fr").status_code, 404)
        self.assertEqual(self.get_capture("..%2Fx").status_code, 404)
        self.assertEqual(self.client.get("/api/captures/contact", params={"url": "https://a.fr"}).status_code, 401)

    def test_captures_du_parc_et_du_test_separees(self):
        # Un audit de test sur le même site n'écrase pas la capture du parc.
        self.assertEqual(self.get_capture("contact", scope="test").status_code, 404)
        self.shoot("https://a.fr", "contact", "test", b"test")
        self.assertEqual(self.get_capture("contact", scope="test").content, b"\x89PNG test")
        self.assertEqual(self.get_capture("contact").content, b"\x89PNG parc")

    def test_clients_homonymes_ne_partagent_pas_leurs_captures(self):
        other = {**self.SITE, "url": "https://b.fr"}  # même nom de client « Mon Site »
        self.write(self.parc, [self.SITE, other])
        self.shoot("https://b.fr", "contact", "parc", b"b")
        self.assertEqual(self.get_capture("contact").content, b"\x89PNG parc")
        self.assertEqual(self.get_capture("contact", url="https://b.fr").content, b"\x89PNG b")

    def test_verdict_range_les_captures_signalees(self):
        r = self.post("broken")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["verdict"]["flagged"], ["contact"])  # l'accueil (92) n'est pas signalé
        self.assertTrue(os.listdir(os.path.join(self.labels, "broken"))[0].startswith("a.fr_contact_"))
        self.assertEqual(self.overview()["verdict"]["verdict"], "broken")

        # Changement d'avis : la copie passe de broken à healthy.
        self.post("healthy")
        self.assertEqual(os.listdir(os.path.join(self.labels, "broken")), [])
        self.assertEqual(len(os.listdir(os.path.join(self.labels, "healthy"))), 1)

        # Retrait du verdict : la copie disparaît.
        self.post(None)
        self.assertEqual(os.listdir(os.path.join(self.labels, "healthy")), [])
        self.assertEqual(self.post("autre").status_code, 400)
        self.assertEqual(self.post("broken", scope="x").status_code, 400)

    def test_verdict_valable_tant_que_la_capture_n_est_pas_refaite(self):
        self.post("broken")
        # Audit d'autres sites (date globale du dernier audit changée) : le verdict tient.
        self.write(self.parc_last, {"finished_at": "2030-01-01 10:00:00"})
        self.assertEqual(self.overview()["verdict"]["verdict"], "broken")
        # Capture du site refaite : il faut un nouvel avis.
        path = captures.capture_path("https://a.fr", "contact", "parc")
        os.utime(path, (os.path.getatime(path), os.path.getmtime(path) + 60))
        self.assertIsNone(self.overview()["verdict"])

    def test_verdicts_du_parc_et_du_test_independants(self):
        self.shoot("https://a.fr", "contact", "test", b"test")
        self.post("broken")
        self.post("healthy", scope="test")
        self.assertEqual(self.overview()["verdict"]["verdict"], "broken")
        self.assertEqual(self.overview("test")["verdict"]["verdict"], "healthy")
        # Les copies du parc ne sont pas effacées par le verdict de test.
        self.assertEqual(len(os.listdir(os.path.join(self.labels, "broken"))), 1)
        self.assertEqual(len(os.listdir(os.path.join(self.labels, "healthy"))), 1)

    def retake(self, capture="contact"):
        """Le site est réaudité : la capture est refaite (heure de fichier changée)."""
        path = captures.capture_path("https://a.fr", capture, "parc")
        os.utime(path, (os.path.getatime(path), os.path.getmtime(path) + 60))

    def test_un_nouvel_avis_apres_un_nouvel_audit_garde_les_anciennes_images(self):
        self.post("broken")
        self.retake()
        with mock.patch.object(ia_verdicts, "now_utc", return_value="2030-01-02 10:00:00"):
            self.post("healthy")
        # L'ancienne capture jugée « cassé » reste : c'est une donnée d'entraînement.
        self.assertEqual(len(os.listdir(os.path.join(self.labels, "broken"))), 1)
        self.assertEqual(len(os.listdir(os.path.join(self.labels, "healthy"))), 1)
        self.assertEqual(self.overview()["verdict"]["verdict"], "healthy")
        # Retirer le nouvel avis ne touche pas à l'archive.
        self.post(None)
        self.assertEqual(len(os.listdir(os.path.join(self.labels, "broken"))), 1)
        self.assertEqual([i["verdict"] for i in self.labels_list()["labels"]], ["broken"])

    def labels_list(self):
        r = self.client.get("/api/ia-labels", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_liste_des_images_rangees(self):
        self.assertEqual(self.labels_list(), {"labels": [], "counts": {"broken": 0, "healthy": 0}, "jeu_de_test": 0})
        self.post("broken")
        data = self.labels_list()
        self.assertEqual(data["counts"], {"broken": 1, "healthy": 0})
        item = data["labels"][0]
        self.assertTrue(item["file"].startswith("broken/a.fr_contact_"))
        self.assertEqual({k: item[k] for k in ("verdict", "capture", "url", "client", "scope", "score", "jeu_de_test")},
                         {"verdict": "broken", "capture": "contact", "url": "https://a.fr", "client": "Mon Site",
                          "scope": "parc", "score": 31, "jeu_de_test": False})
        self.assertEqual(self.client.get("/api/ia-labels").status_code, 401)

    def test_site_du_jeu_de_test_signale(self):
        eval_file = os.path.join(self.tmp.name, "eval_sites.txt")
        with open(eval_file, "w", encoding="utf-8") as f:
            f.write("# commentaire\nMON SITE\n")
        self.patch(eval_sites, "EVAL_SITES_FILE", eval_file)
        self.post("healthy")
        data = self.labels_list()
        self.assertEqual((data["jeu_de_test"], data["labels"][0]["jeu_de_test"]), (1, True))

    def test_image_servie_sans_sortir_du_dossier(self):
        self.post("broken")
        name = self.labels_list()["labels"][0]["file"]
        r = self.client.get(f"/api/ia-labels/image/{name}", headers=self.h)
        self.assertEqual((r.status_code, r.headers["content-type"], r.content), (200, "image/png", b"\x89PNG parc"))
        with open(os.path.join(self.tmp.name, "secret.png"), "wb") as f:
            f.write(b"secret")
        for path in ("broken/..%2F..%2Fsecret.png", "autre/x.png", "broken/.x.png", "broken/inconnu.png", "broken/%2Fetc%2Fpasswd"):
            self.assertIn(self.client.get(f"/api/ia-labels/image/{path}", headers=self.h).status_code, (404, 405), path)
        self.assertIsNone(ia_verdicts.label_path("broken", "../../secret.png"))
        self.assertEqual(self.client.get(f"/api/ia-labels/image/{name}").status_code, 401)

    TICKET_ENV = {"BREVO_API_KEY": "k", "MAIL_FROM": "sante@x.fr", "TICKET_MAIL_TO": "cheffe@x.fr", "MAIL_TO": "equipe@x.fr"}

    def actions_list(self, scope="parc"):
        r = self.client.get("/api/actions", params={"scope": scope}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_site_casse_arrive_dans_les_actions_et_suit_le_verdict(self):
        self.assertEqual(self.actions_list()["actions"], [])
        self.post("broken")
        items = self.actions_list()["actions"]
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["status"], items[0]["client"], items[0]["flagged"]), ("a_traiter", "Mon Site", ["contact"]))
        self.assertIn("Mon Site", items[0]["ticket"]["subject"])
        self.post("broken")  # même site : l'action est mise à jour, pas doublée
        self.assertEqual(len(self.actions_list()["actions"]), 1)
        self.post("healthy")  # fausse alerte avant tout ticket : l'action disparaît
        self.assertEqual(self.actions_list()["actions"], [])
        self.post("broken")
        self.post(None)
        self.assertEqual(self.actions_list()["actions"], [])
        self.assertEqual(self.actions_list("test")["actions"], [])
        self.assertEqual(self.client.get("/api/actions", params={"scope": "x"}, headers=self.h).status_code, 400)
        self.assertEqual(self.client.get("/api/actions").status_code, 401)

    def test_ticket_envoye_a_la_cheffe_de_projet(self):
        import base64
        self.post("broken")
        action_id = self.actions_list()["actions"][0]["id"]
        send = lambda message: self.client.post(f"/api/actions/{action_id}/ticket", json={"message": message}, headers=self.h)

        with mock.patch.dict(os.environ, {"BREVO_API_KEY": "", "TICKET_MAIL_TO": ""}):
            self.assertIn("TICKET_MAIL_TO", self.actions_list()["ticket_problem"])
            self.assertEqual(send("Bonjour").status_code, 400)  # pas configuré : rien ne part

        with mock.patch.dict(os.environ, self.TICKET_ENV), mock.patch.object(mailer.requests, "post") as post:
            post.return_value.status_code = 201
            self.assertEqual(send("  ").status_code, 400)
            r = send("Bonjour <script>alert(1)</script>\nMerci")
            self.assertEqual(r.status_code, 200, r.text)
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["to"], [{"email": "cheffe@x.fr"}])  # pas MAIL_TO
            self.assertNotIn("<script>", payload["htmlContent"])
            self.assertIn("&lt;script&gt;", payload["htmlContent"])
            self.assertEqual(base64.b64decode(payload["attachment"][0]["content"]), b"\x89PNG parc")
            self.assertTrue(payload["attachment"][0]["name"].startswith("a.fr_contact_"))
            self.assertEqual(r.json()["action"]["status"], "ticket")
            self.assertEqual(send("Encore").status_code, 400)  # déjà envoyé
            self.assertEqual(post.call_count, 1)

        # Ticket parti : changer d'avis ne retire plus l'action.
        self.post("healthy")
        self.assertEqual(self.actions_list()["actions"][0]["status"], "ticket")
        r = self.client.post(f"/api/actions/{action_id}/resolve", headers=self.h)
        self.assertEqual(r.json()["action"]["status"], "resolue")
        resolved_at = r.json()["action"]["resolved_at"]
        with mock.patch.object(actions, "now_utc", return_value="2031-01-01 00:00:00"):
            again = self.client.post(f"/api/actions/{action_id}/resolve", headers=self.h).json()["action"]
        self.assertEqual(again["resolved_at"], resolved_at)  # déjà résolue : date inchangée
        self.assertEqual(self.client.post("/api/actions/inconnue/resolve", headers=self.h).status_code, 404)
        self.assertEqual(self.client.post(f"/api/actions/{action_id}/resolve").status_code, 401)
        # Un nouveau « cassé » après résolution ouvre une nouvelle action.
        with mock.patch.object(ia_verdicts, "now_utc", return_value="2031-01-02 10:00:00"):
            self.post("broken")
        self.assertEqual([a["status"] for a in self.actions_list()["actions"]], ["a_traiter", "resolue"])

    def test_action_retiree_sans_ticket_et_qui_survit_a_un_nouvel_audit(self):
        self.post("broken")
        self.retake()  # nouvel audit : le verdict n'est plus « en cours » dans la fiche...
        items = self.actions_list()["actions"]
        self.assertEqual([a["status"] for a in items], ["a_traiter"])  # ...mais l'action reste
        r = self.client.post(f"/api/actions/{items[0]['id']}/resolve", headers=self.h)  # site réparé : on la retire
        self.assertEqual(r.json()["action"]["status"], "resolue")
        self.assertEqual([a["status"] for a in self.actions_list()["actions"]], ["resolue"])

    def test_un_ticket_ouvert_bloque_un_second_envoi(self):
        self.post("broken")
        action_id = self.actions_list()["actions"][0]["id"]
        with mock.patch.dict(os.environ, self.TICKET_ENV), mock.patch.object(mailer.requests, "post") as post:
            post.return_value.status_code = 201
            self.client.post(f"/api/actions/{action_id}/ticket", json={"message": "Bonjour"}, headers=self.h)
            # Nouvel avis « cassé » sur le même site pendant que le ticket est ouvert : pas de second ticket proposé.
            with mock.patch.object(ia_verdicts, "now_utc", return_value="2031-01-02 10:00:00"):
                self.post("broken")
            self.assertEqual([a["status"] for a in self.actions_list()["actions"]], ["ticket"])
            self.assertEqual(post.call_count, 1)

    def test_brevo_refuse_le_ticket(self):
        self.post("broken")
        action_id = self.actions_list()["actions"][0]["id"]
        with mock.patch.dict(os.environ, self.TICKET_ENV), mock.patch.object(mailer.requests, "post") as post:
            post.return_value.status_code = 401
            post.return_value.text = '{"code":"unauthorized"}'
            r = self.client.post(f"/api/actions/{action_id}/ticket", json={"message": "Bonjour"}, headers=self.h)
        self.assertEqual(r.status_code, 502)
        self.assertEqual(self.actions_list()["actions"][0]["status"], "a_traiter")  # rien n'a changé

    def test_zip_du_jeu_d_entrainement(self):
        import io
        import zipfile
        self.assertEqual(self.client.get("/api/ia-labels.zip", headers=self.h).status_code, 404)  # rien de rangé
        self.post("broken")
        r = self.client.get("/api/ia-labels.zip", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("attachment", r.headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            names = z.namelist()
            self.assertEqual(len(names), 2)
            image = next(n for n in names if n.startswith("broken/a.fr_contact_"))
            self.assertEqual(z.read(image), b"\x89PNG parc")
            self.assertEqual(json.loads(z.read("labels.json"))[0]["file"], image)
        self.assertEqual(self.client.get("/api/ia-labels.zip").status_code, 401)


class SiteJobRunnerTests(TempFiles):
    """Le runner commun : succès, erreurs isolées par site, garde-fous, licence Breakdance."""

    def setUp(self):
        super().setUp()
        import main
        self.main = main
        main._pz_jobs.clear()
        self.patch(main, "_BD_PACE_SECONDS", (0, 0))
        self.patch(main.job_guard, "resolve_ip", lambda url: "10." + str(abs(hash(url)) % 250) + ".0.1")
        self.refreshed = []
        self.patch(main, "refresh_site_in_results", lambda url: self.refreshed.append(url) or {"success": True})

    def run_job(self, urls, action, refresh_after=True):
        self.main._pz_jobs["j"] = {"finished": False, "aborted_reason": None, "slug": "x",
                                   "sites": {u: {"status": "pending"} for u in urls}}
        asyncio.run(self.main._run_site_job("j", urls, action, "test", refresh_after))
        return self.main._pz_jobs["j"]

    def test_succes_et_champs_publies(self):
        job = self.run_job(["https://a.fr"], lambda url, state: {"success": True, "message": "ok", "fields": {"deleted": True}})
        self.assertTrue(job["finished"])
        self.assertEqual(job["sites"]["https://a.fr"], {"status": "done", "message": "ok", "deleted": True})
        self.assertEqual(self.refreshed, ["https://a.fr"])

    def test_activation_desactivation_publient_l_etat_et_l_avertissement(self):
        replies = {
            "https://a.fr": {"success": True, "message": "Plugin activé", "warning": "unexpected_output"},
            "https://b.fr": {"success": True, "message": "Plugin déjà actif"},
        }
        with mock.patch.object(self.main, "activate_plugin_via_agent", lambda url, path: replies[url]), \
             mock.patch.object(self.main, "refresh_site_in_results", self.relu(True)):
            job = self.run_job(list(replies), self.main._plugin_action("activate", "akismet/akismet.php"), refresh_after=False)
        a, b = job["sites"]["https://a.fr"], job["sites"]["https://b.fr"]
        self.assertEqual((a["status"], a["is_active"], a["message"]), ("done", True, "Plugin activé"))
        self.assertIn("texte", a["warning"])
        self.assertEqual((b["status"], b["message"]), ("done", "Plugin déjà actif"))
        self.assertNotIn("warning", b)

        with mock.patch.object(self.main, "deactivate_plugin_via_agent",
                               lambda url, path: {"success": False, "error": "404 - Route deactivate-plugin non disponible"}), \
             mock.patch.object(self.main, "refresh_site_in_results", self.relu(True)):
            job = self.run_job(["https://a.fr"], self.main._plugin_action("deactivate", "akismet/akismet.php"), refresh_after=False)
        self.assertEqual(job["sites"]["https://a.fr"]["status"], "error")
        self.assertIn("état relu sur le site : actif", job["sites"]["https://a.fr"]["message"])

    def relu(self, is_active):
        """refresh_site_in_results simulé : le site relu a akismet dans l'état donné."""
        def refresh(url):
            self.refreshed.append(url)
            return {"success": True, "plugins_installed": [{"path": "akismet/akismet.php", "is_active": is_active}]}
        return refresh

    def test_echec_de_l_activation_mais_plugin_actif_a_la_relecture(self):
        # Erreur 500 après l'enregistrement du plugin comme actif : l'interface doit le dire.
        with mock.patch.object(self.main, "activate_plugin_via_agent",
                               lambda url, path: {"success": False, "error": "Erreur PHP fatale du plugin pendant l'activation (HTTP 500)"}), \
             mock.patch.object(self.main, "refresh_site_in_results", self.relu(True)):
            job = self.run_job(["https://a.fr"], self.main._plugin_action("activate", "akismet/akismet.php"), refresh_after=False)
        site = job["sites"]["https://a.fr"]
        self.assertEqual(site["status"], "error")
        self.assertIn("état relu sur le site : actif", site["message"])
        self.assertEqual(self.refreshed, ["https://a.fr"])

    def test_agent_injoignable_pas_de_relecture(self):
        with mock.patch.object(self.main, "activate_plugin_via_agent",
                               lambda url, path: {"success": False, "error": "Délai de connexion dépassé (serveur injoignable ou IP bloquée)"}):
            job = self.run_job(["https://a.fr"], self.main._plugin_action("activate", "akismet/akismet.php"), refresh_after=False)
        self.assertEqual(job["sites"]["https://a.fr"]["status"], "error")
        self.assertEqual(self.refreshed, [])

    def test_succes_mais_relecture_impossible_enregistre_l_etat_annonce(self):
        saved = []
        with mock.patch.object(self.main, "deactivate_plugin_via_agent", lambda url, path: {"success": True, "message": "Plugin désactivé"}), \
             mock.patch.object(self.main, "refresh_site_in_results", lambda url: {"success": False, "error": "Agent injoignable"}), \
             mock.patch.object(self.main, "set_plugin_active_in_results", lambda *a: saved.append(a) or True):
            job = self.run_job(["https://a.fr"], self.main._plugin_action("deactivate", "akismet/akismet.php"), refresh_after=False)
        self.assertEqual((job["sites"]["https://a.fr"]["status"], job["sites"]["https://a.fr"]["is_active"]), ("done", False))
        self.assertEqual(saved, [("https://a.fr", "akismet/akismet.php", False)])

    def test_succes_annonce_mais_etat_relu_contraire(self):
        with mock.patch.object(self.main, "deactivate_plugin_via_agent", lambda url, path: {"success": True, "message": "Plugin désactivé"}), \
             mock.patch.object(self.main, "refresh_site_in_results", self.relu(True)):
            job = self.run_job(["https://a.fr"], self.main._plugin_action("deactivate", "akismet/akismet.php"), refresh_after=False)
        site = job["sites"]["https://a.fr"]
        self.assertEqual((site["status"], site["is_active"]), ("error", True))
        self.assertIn("relu actif", site["message"])

    def test_pas_de_relecture_quand_l_action_la_fait_deja(self):
        self.run_job(["https://a.fr"], lambda url, state: {"success": True, "message": "ok"}, refresh_after=False)
        self.assertEqual(self.refreshed, [])

    def test_un_echec_est_isole(self):
        def action(url, state):
            return {"success": url != "https://b.fr", "error": "boom", "message": "ok"}

        job = self.run_job(["https://a.fr", "https://b.fr", "https://c.fr"], action)
        self.assertEqual({u: s["status"] for u, s in job["sites"].items()},
                         {"https://a.fr": "done", "https://b.fr": "error", "https://c.fr": "done"})
        self.assertEqual(job["sites"]["https://b.fr"]["message"], "boom")
        self.assertNotIn("https://b.fr", self.refreshed)  # pas de relecture après un échec

    def test_une_exception_ne_fait_pas_tomber_le_job(self):
        def action(url, state):
            if url == "https://b.fr":
                raise RuntimeError("zip supprimé")
            return {"success": True, "message": "ok"}

        job = self.run_job(["https://a.fr", "https://b.fr"], action)
        self.assertTrue(job["finished"])
        self.assertEqual(job["sites"]["https://b.fr"]["status"], "error")
        self.assertIn("zip supprimé", job["sites"]["https://b.fr"]["message"])
        self.assertEqual(job["sites"]["https://a.fr"]["status"], "done")

    def test_statut_final_error_avec_champs_conserves(self):
        job = self.run_job(["https://a.fr"], lambda url, state: {
            "success": True, "status": "error", "message": "Installé, mais licence non activée", "fields": {"installed": True}})
        site = job["sites"]["https://a.fr"]
        self.assertEqual((site["status"], site["installed"]), ("error", True))
        self.assertEqual(self.refreshed, ["https://a.fr"])  # le plugin est bien installé : on relit le site

    def test_le_job_s_arrete_apres_des_refus_403_consecutifs(self):
        # Une IP par site, pour ne pas déclencher le blocage par hébergeur : seul le streak 403 joue.
        urls = [f"https://s{i}.fr" for i in range(job_guard.BLOCKING_STREAK_THRESHOLD + 3)]
        job = self.run_job(urls, lambda url, state: {"success": False, "error": "403 - Accès refusé"})
        self.assertTrue(job["finished"])
        self.assertIsNotNone(job["aborted_reason"])
        self.assertTrue(any(s["status"] == "skipped" for s in job["sites"].values()))

    def test_les_sites_d_un_meme_hebergeur_injoignable_sont_ignores(self):
        self.patch(self.main.job_guard, "resolve_ip", lambda url: "1.2.3.4")
        urls = [f"https://s{i}.fr" for i in range(6)]
        job = self.run_job(urls, lambda url, state: {"success": False, "error": "Délai de connexion dépassé"})
        self.assertGreaterEqual(sum(s["status"] == "skipped" for s in job["sites"].values()), 1)


class InstallLicenseTests(unittest.TestCase):
    """Clé de licence Breakdance appliquée après l'installation, et seulement pour Breakdance."""

    def setUp(self):
        import main
        self.main = main
        self.meta = {"sha256": "a" * 64, "version": "2.8.3"}
        self.activations = []
        patches = [
            mock.patch.object(main.plugin_zip, "get_meta", lambda slug: self.meta),
            mock.patch.object(main.plugin_zip, "build_download_url", lambda slug, sha: "https://backend.test/dl/x"),
            mock.patch.object(main, "install_plugin_zip", lambda url, zip_url, sha: {
                "success": True, "message": "Plugin installé", "installed": True,
                "old_version": None, "new_version": "2.8.3", "is_active": True}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def activate(self, result):
        def fake(url, key):
            self.activations.append((url, key))
            return result
        p = mock.patch.object(self.main, "activate_license_via_agent", fake)
        p.start()
        self.addCleanup(p.stop)

    def run_action(self, slug, key, state=None):
        return self.main._install_action(slug, key)("https://a.fr", state if state is not None else {})

    def test_breakdance_avec_cle_valide(self):
        self.activate({"success": True, "message": "Licence activée"})
        res = self.run_action("breakdance", "  ma-cle  ")
        self.assertEqual((res["status"], res["message"]), ("done", "Licence activée"))
        self.assertEqual(self.activations, [("https://a.fr", "ma-cle")])  # clé nettoyée
        self.assertEqual(res["fields"]["new_version"], "2.8.3")

    def test_breakdance_cle_refusee_laisse_le_plugin_installe(self):
        self.activate({"success": False, "error": "Clé invalide"})
        res = self.run_action("breakdance", "mauvaise")
        self.assertEqual(res["status"], "error")
        self.assertIn("Clé invalide", res["message"])
        self.assertTrue(res["success"])  # l'installation, elle, a réussi
        self.assertTrue(res["fields"]["installed"])

    def test_breakdance_sans_cle(self):
        self.activate({"success": True})
        for key in (None, "", "   "):
            res = self.run_action("breakdance", key)
            self.assertIn("aucune clé", res["message"])
        self.assertEqual(self.activations, [])

    def test_un_autre_plugin_ignore_la_cle(self):
        self.activate({"success": True})
        res = self.run_action("mon-plugin", "ma-cle")
        self.assertEqual((res["status"], res["message"]), ("done", "Plugin installé"))
        self.assertEqual(self.activations, [])

    def test_zip_supprime_entre_temps(self):
        self.meta = None
        with self.assertRaises(RuntimeError):
            self.run_action("mon-plugin", None)

    def test_echec_d_installation_remonte_tel_quel(self):
        with mock.patch.object(self.main, "install_plugin_zip", lambda *a: {"success": False, "error": "502 zip injoignable"}):
            res = self.run_action("breakdance", "cle")
        self.assertEqual(res, {"success": False, "error": "502 zip injoignable"})


if __name__ == "__main__":
    unittest.main()
