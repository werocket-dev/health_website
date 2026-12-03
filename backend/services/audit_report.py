"""
Mail envoyé à la fin de chaque audit complet du parc (captures + IA + versions) : le contenu
du bloc « À traiter » du tableau de bord, plus la santé visuelle du parc.

Les lignes reprennent buildToDos() de frontend/app/(app)/_dashboard/DashboardView.tsx :
même ordre, mêmes titres, mêmes liens. À garder en phase si l'une change.
"""
import html
import re
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

import requests

CAPTURE_LABEL = {"accueil": "Accueil", "contact": "Contact", "mobile": "Mobile"}
LEVELS = {
    "urgent": ("Urgent", "#DC2626"),
    "surveiller": ("À surveiller", "#B45309"),
    "info": ("Info", "#8A9099"),
}
INK, MUTED, BORDER = "#17191C", "#5C636B", "#E6E7E8"
_DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


# ---------------------------------------------------------------------------
# Petits utilitaires (équivalents de lib/format.ts et lib/wordpress.ts)
# ---------------------------------------------------------------------------

def plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n <= 1 else (many or one + 's')}"


def some_names(names, max_names: int = 2) -> str:
    """« A, B et 3 autres » : quelques noms, pour donner une idée sans tout lister."""
    clean = list(dict.fromkeys(n for n in names if n))
    if len(clean) <= max_names:
        return ", ".join(clean)
    rest = len(clean) - max_names
    return f"{', '.join(clean[:max_names])} et {rest} autre{'s' if rest > 1 else ''}"


def _version_tuple(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in v.split("."))


def compare_versions(a: str, b: str) -> int:
    ta, tb = _version_tuple(a), _version_tuple(b)
    width = max(len(ta), len(tb))
    ta, tb = ta + (0,) * (width - len(ta)), tb + (0,) * (width - len(tb))
    return (ta > tb) - (ta < tb)


def is_wordpress_outdated(version: Optional[str], latest: Optional[str]) -> bool:
    return bool(latest and version and re.match(r"^\d+(\.\d+)*$", version) and compare_versions(version, latest) < 0)


def fetch_latest_wordpress() -> Optional[str]:
    """Dernière version de WordPress publiée, None si api.wordpress.org ne répond pas
    (la ligne « WordPress à mettre à jour » est alors simplement absente du mail)."""
    try:
        r = requests.get("https://api.wordpress.org/core/version-check/1.7/", timeout=10)
        return (r.json().get("offers") or [{}])[0].get("version")
    except Exception:
        return None


def _is_unused_theme(theme: dict) -> bool:
    return not theme.get("is_active") and not theme.get("is_parent_of_active")


def sites_link(filtre: str, site: Optional[str] = None) -> str:
    return f"/sites?filtre={filtre}" + (f"&site={quote(site, safe='')}" if site else "")


def format_date(iso: Optional[str]) -> str:
    """« lundi 7 déc. à 04:12 » (heure de Paris si le fuseau est disponible)."""
    try:
        dt = datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
    except ValueError:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("Europe/Paris"))
    except Exception:
        pass  # pas de base des fuseaux dans l'image : on reste en UTC
    return f"{_DAYS[dt.weekday()]} {dt.day} {_MONTHS[dt.month - 1]} à {dt:%H:%M}"


# ---------------------------------------------------------------------------
# Lignes « À traiter »
# ---------------------------------------------------------------------------

def build_todos(recap: dict, latest_wp: Optional[str]) -> list[dict]:
    """Lignes « À traiter », de la plus grave à la moins grave (cf. buildToDos côté front)."""
    rows: list[dict] = []
    ia = recap.get("ia_sante") or {}
    plugins = recap.get("plugin_frequency") or []

    def add(level, title, detail, href):
        rows.append({"level": level, "title": title, "detail": detail, "href": href})

    exposed = [(p["plugin_name"], s["url"]) for p in plugins for s in p["sites"]
               if s.get("risk") == "CRITIQUE" and s.get("is_active") is False]
    if exposed:
        add("urgent",
            f"Alerte sécurité : {plural(len({e[0] for e in exposed}), 'plugin inactif', 'plugins inactifs')} avec une faille critique",
            f"{some_names(e[0] for e in exposed)} sur {plural(len({e[1] for e in exposed}), 'site')}",
            "/plugins?risque=critique&inactifs=1")

    broken = ia.get("a_corriger") or []
    if broken:
        one = broken[0] if len(broken) == 1 else None
        add("urgent",
            "1 site semble cassé — score IA à corriger" if one else f"{len(broken)} sites semblent cassés — score IA à corriger",
            f"{one['client']} · page {CAPTURE_LABEL.get(one['pire_capture'], one['pire_capture'])} {one['pire_score']} %"
            if one else some_names(s.get("client") for s in broken),
            sites_link("ia-a-corriger", one["url"] if one else None))

    http_erreur = recap.get("http_erreur") or []
    if http_erreur:
        add("urgent", f"{plural(len(http_erreur), 'site')} en erreur HTTP",
            some_names(f"{s.get('client')} ({s.get('http_status')})" for s in http_erreur),
            sites_link("erreur-http"))

    critical = [(p["plugin_name"], s["url"]) for p in plugins for s in p["sites"] if s.get("risk") == "CRITIQUE"]
    all_updates = sum(p.get("sites_count", 0) for p in plugins)
    if critical:
        add("urgent", f"{plural(len(critical), 'mise à jour critique', 'mises à jour critiques')} de plugins",
            f"{some_names(c[0] for c in critical)} sur {plural(len({c[1] for c in critical}), 'site')}",
            "/plugins?risque=critique")

    outdated = [s for s in recap.get("wp_versions") or [] if is_wordpress_outdated(s.get("version"), latest_wp)]
    if outdated:
        versions = sorted({s["version"] for s in outdated}, key=_version_tuple)
        add("urgent", "WordPress à mettre à jour",
            f"{plural(len(outdated), 'site')} en {' / '.join(versions[:3])}{'…' if len(versions) > 3 else ''} → {latest_wp}",
            sites_link("wp-a-mettre-a-jour"))

    licenses = recap.get("breakdance_licenses_a_verifier") or []
    if licenses:
        add("surveiller", f"{plural(len(licenses), 'licence Breakdance', 'licences Breakdance')} à vérifier",
            some_names(s.get("client") for s in licenses), "/plugins?onglet=licences")

    to_check = ia.get("a_verifier") or []
    if to_check:
        add("surveiller", f"{plural(len(to_check), 'site')} à vérifier — score IA moyen",
            some_names(s.get("client") for s in to_check), sites_link("ia-a-verifier"))

    php = recap.get("php_obsolete") or []
    if php:
        add("surveiller", f"{plural(len(php), 'site')} en PHP obsolète",
            some_names(f"{s.get('client')} ({s.get('php_version')})" for s in php), sites_link("php-obsolete"))

    others = all_updates - len(critical)
    if others > 0:
        add("info",
            f"{plural(others, 'autre mise à jour', 'autres mises à jour')} de plugins" if critical
            else f"{plural(others, 'mise à jour', 'mises à jour')} de plugins",
            "Risque faible ou moyen" if critical else some_names(p["plugin_name"] for p in plugins),
            "/plugins")

    themes = recap.get("sites_trop_de_themes") or []
    if themes:
        removable = sum(1 for s in themes for t in s.get("themes") or [] if _is_unused_theme(t))
        add("info", f"{plural(len(themes), 'site')} avec des thèmes inutilisés",
            f"{themes[0].get('client')} · {themes[0].get('themes_count')} thèmes installés, {removable} supprimable{'s' if removable > 1 else ''}"
            if len(themes) == 1 else f"{removable} thèmes supprimables",
            sites_link("themes-inutilises", themes[0].get("url") if len(themes) == 1 else None))

    inactive = recap.get("plugins_inactifs") or []
    if inactive:
        count = len({p.get("path") for s in inactive for p in s.get("plugins") or []})
        add("info", f"{plural(count, 'plugin inactif', 'plugins inactifs')} sur {plural(len(inactive), 'site')}",
            some_names(p.get("name") for s in inactive for p in s.get("plugins") or []),
            sites_link("plugins-inactifs", inactive[0].get("url") if len(inactive) == 1 else None))

    return rows


# ---------------------------------------------------------------------------
# Mise en forme du mail
# ---------------------------------------------------------------------------

def _dashboard_base(dashboard_url: Optional[str]) -> Optional[str]:
    """URL du tableau de bord sans « / » final, ou None si absente ou encore au format d'exemple."""
    url = (dashboard_url or "").strip().rstrip("/")
    if not re.match(r"^https?://[^/.\s]+\.[^\s]+$", url) or "..." in url:
        return None
    return url


def _wrap(title: str, intro: str, body: str, base: Optional[str]) -> str:
    button = (f'<p style="margin:24px 0 0"><a href="{html.escape(base)}/" style="display:inline-block;background:{INK};'
              f'color:#FFFFFF;text-decoration:none;font-weight:600;font-size:14px;padding:10px 18px;border-radius:6px">'
              "Ouvrir le tableau de bord</a></p>") if base else ""
    return f"""<!DOCTYPE html>
<html lang="fr"><body style="margin:0;padding:24px;background:#F5F5F4;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:{INK}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;margin:0 auto;background:#FFFFFF;border:1px solid {BORDER};border-radius:12px">
<tr><td style="padding:24px 24px 8px">
<h1 style="margin:0 0 6px;font-size:20px">{html.escape(title)}</h1>
<p style="margin:0;font-size:14px;color:{MUTED}">{intro}</p>
</td></tr>
<tr><td style="padding:8px 24px 24px">{body}{button}</td></tr>
</table>
<p style="max-width:640px;margin:12px auto 0;font-size:12px;color:{MUTED};text-align:center">Mail automatique de WeRocket Santé, envoyé à la fin de chaque audit complet du parc.</p>
</body></html>"""


def render_success(recap: dict, latest_wp: Optional[str], started_at: Optional[str], finished_at: Optional[str],
                   dashboard_url: Optional[str]) -> tuple[str, str, str]:
    """(objet, HTML, texte) du mail de fin d'audit réussi."""
    rows = build_todos(recap, latest_wp)
    base = _dashboard_base(dashboard_url)
    n_urgent = sum(r["level"] == "urgent" for r in rows)
    n_watch = sum(r["level"] == "surveiller" for r in rows)
    when = format_date(finished_at)

    if n_urgent:
        subject = f"Audit du parc : {plural(n_urgent, 'point urgent', 'points urgents')}"
    elif n_watch:
        subject = f"Audit du parc : {plural(n_watch, 'point', 'points')} à surveiller"
    else:
        subject = "Audit du parc : rien d'urgent"
    subject += f" ({when.split(' à ')[0]})"

    ia = recap.get("ia_sante") or {}
    stats = [
        ("Sites audités", recap.get("total_sites", 0), INK),
        ("OK", ia.get("ok", 0), "#15803D"),
        ("À vérifier", len(ia.get("a_verifier") or []), LEVELS["surveiller"][1]),
        ("À corriger", len(ia.get("a_corriger") or []), LEVELS["urgent"][1]),
        ("Erreur HTTP", ia.get("erreur_http", 0), LEVELS["urgent"][1]),
    ]
    stats_html = "".join(
        f'<td style="padding:10px 8px;text-align:center;border:1px solid {BORDER}">'
        f'<div style="font-size:20px;font-weight:700;color:{color}">{value}</div>'
        f'<div style="font-size:11px;color:{MUTED}">{label}</div></td>'
        for label, value, color in stats)
    body = (f'<h2 style="margin:16px 0 8px;font-size:14px">Santé visuelle (IA)</h2>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse"><tr>{stats_html}</tr></table>'
            f'<h2 style="margin:24px 0 8px;font-size:14px">À traiter ({len(rows)})</h2>')
    if rows:
        items = []
        for r in rows:
            label, color = LEVELS[r["level"]]
            title = html.escape(r["title"])
            if base:
                title = f'<a href="{html.escape(base + r["href"])}" style="color:{INK};text-decoration:none">{title}</a>'
            items.append(
                f'<tr><td style="padding:10px 0;border-top:1px solid {BORDER};width:96px;vertical-align:top;'
                f'font-size:12px;font-weight:600;color:{color}">● {label}</td>'
                f'<td style="padding:10px 0;border-top:1px solid {BORDER};vertical-align:top">'
                f'<div style="font-size:14px;font-weight:600">{title}</div>'
                f'<div style="font-size:12px;color:{MUTED};margin-top:2px">{html.escape(r["detail"])}</div></td></tr>')
        body += f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">{"".join(items)}</table>'
    else:
        body += f'<p style="font-size:14px;color:{MUTED}">Rien à traiter pour l\'instant.</p>'

    intro = f"Audit complet terminé {html.escape(when)}" + (f" (lancé {html.escape(format_date(started_at))})" if started_at else "") + "."
    text_lines = [f"Audit complet du parc terminé {when}.", "",
                  "Santé visuelle (IA) : " + ", ".join(f"{label} {value}" for label, value, _ in stats), "",
                  f"À traiter ({len(rows)}) :"]
    text_lines += [f"- [{LEVELS[r['level']][0]}] {r['title']} — {r['detail']}" for r in rows] or ["Rien à traiter pour l'instant."]
    if base:
        text_lines += ["", f"Tableau de bord : {base}/"]
    return subject, _wrap("Audit complet du parc", intro, body, base), "\n".join(text_lines)


def render_failure(reason: str, started_at: Optional[str], dashboard_url: Optional[str]) -> tuple[str, str, str]:
    """(objet, HTML, texte) du mail envoyé quand l'audit complet s'est interrompu."""
    base = _dashboard_base(dashboard_url)
    when = format_date(started_at)
    subject = f"⚠️ Audit du parc interrompu ({when.split(' à ')[0]})"
    body = (f'<p style="font-size:14px;margin:16px 0 0"><strong style="color:{LEVELS["urgent"][1]}">Raison :</strong> '
            f'{html.escape(reason)}</p>'
            f'<p style="font-size:14px;color:{MUTED}">Relance l\'audit depuis le tableau de bord une fois le problème corrigé.</p>')
    text = f"L'audit complet du parc lancé {when} s'est interrompu.\nRaison : {reason}"
    if base:
        text += f"\n\nTableau de bord : {base}/"
    return subject, _wrap("Audit du parc interrompu", f"Audit lancé {html.escape(when)}.", body, base), text
