from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import wraps
from hmac import compare_digest
from urllib.parse import urlencode

import requests
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app import oauth
from app.azure_devops import AzureDevOpsClient, AzureDevOpsResponseError
from app.metrics import DEFAULT_WORK_ITEM_TYPES, build_dashboard_metrics

bp = Blueprint("routes", __name__)



def _parse_date_or_default(value: str | None, default: datetime) -> datetime:
    if not value:
        return default
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)



def login_required(view_func):
    @wraps(view_func)
    def _wrapped(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("routes.index"))
        return view_func(*args, **kwargs)

    return _wrapped



def _build_azure_client() -> AzureDevOpsClient:
    return AzureDevOpsClient(
        organization=current_app.config["AZDO_ORG"],
        pat=current_app.config["AZDO_PAT"],
        api_version=current_app.config["AZDO_API_VERSION"],
    )


def _is_placeholder_azure_value(value: str) -> bool:
    normalized = value.strip().lower()
    return not normalized or normalized.startswith("your-") or normalized in {
        "your-organization",
        "your-personal-access-token",
        "organization",
        "personal-access-token",
    }


def _azure_config_error() -> str | None:
    org = current_app.config["AZDO_ORG"]
    pat = current_app.config["AZDO_PAT"]

    if _is_placeholder_azure_value(org):
        return "Defina AZDO_ORG com o nome real da sua organização do Azure DevOps."
    if _is_placeholder_azure_value(pat):
        return "Defina AZDO_PAT com um PAT valido do Azure DevOps."
    return None



def _list_project_boards(client: AzureDevOpsClient, project_name: str) -> list[dict[str, str]]:
    boards: list[dict[str, str]] = []
    teams = client.get_teams(project_name) or []

    for team in teams:
        team_name = team.get("name", "")
        if not team_name:
            continue
        for board in client.get_boards(project_name, team_name) or []:
            board_name = board.get("name", "")
            if not board_name:
                continue
            boards.append(
                {
                    "key": f"{team_name}::{board_name}",
                    "team": team_name,
                    "board": board_name,
                    "label": f"{team_name} / {board_name}",
                }
            )

    boards.sort(key=lambda item: item["label"].lower())
    return boards



def _normalize_selection(options: list[dict[str, str]], selected_key: str) -> str:
    if not options:
        return ""
    valid_keys = {option["key"] for option in options}
    if selected_key in valid_keys:
        return selected_key
    return options[0]["key"]


def _build_dashboard_url(**params: object) -> str:
    filtered = {key: value for key, value in params.items() if value not in (None, "", [], ())}
    query = urlencode(filtered, doseq=True)
    return f"{url_for('routes.dashboard')}?{query}" if query else url_for("routes.dashboard")


def _build_diagnostics_url(**params: object) -> str:
    filtered = {key: value for key, value in params.items() if value not in (None, "", [], ())}
    query = urlencode(filtered, doseq=True)
    return f"{url_for('routes.azure_diagnostics')}?{query}" if query else url_for("routes.azure_diagnostics")


def _resolve_google_redirect_uri() -> str:
    configured_uri = current_app.config["OAUTH_REDIRECT_URI"].strip()
    if configured_uri:
        return configured_uri

    base_uri = url_for("routes.auth_callback", _external=True)
    if base_uri.startswith("http://localhost:"):
        return base_uri.replace("http://localhost:", "http://127.0.0.1:", 1)
    return base_uri


def _resolve_dashboard_filters(client: AzureDevOpsClient, request_args) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    default_from = now - timedelta(days=90)

    from_dt = _parse_date_or_default(request_args.get("from"), default_from)
    to_dt = _parse_date_or_default(request_args.get("to"), now)
    if to_dt < from_dt:
        from_dt, to_dt = to_dt, from_dt

    selected_project = request_args.get("project", "")
    selected_team = request_args.get("team", "")
    selected_board_key = request_args.get("board", "")
    selected_types = [item.strip() for item in request_args.getlist("types") if item.strip()]
    selected_states = [item.strip() for item in request_args.getlist("states") if item.strip()]

    projects = client.get_projects()
    projects.sort(key=lambda p: p.get("name", "").lower())

    if not selected_project and projects:
        selected_project = projects[0]["name"]

    available_teams: list[str] = []
    boards: list[dict[str, str]] = []
    if selected_project:
        all_boards = _list_project_boards(client, selected_project)
        available_teams = sorted({board["team"] for board in all_boards})
        if not selected_team and available_teams:
            selected_team = available_teams[0]
        boards = [board for board in all_boards if not selected_team or board["team"] == selected_team]

    selected_board_key = _normalize_selection(boards, selected_board_key)

    return {
        "now": now,
        "from_dt": from_dt,
        "to_dt": to_dt,
        "selected_project": selected_project,
        "selected_team": selected_team,
        "selected_board_key": selected_board_key,
        "selected_types": selected_types,
        "selected_states": selected_states,
        "projects": projects,
        "boards": boards,
        "available_teams": available_teams,
    }


def _collect_azure_diagnostics(client: AzureDevOpsClient, filters: dict[str, object]) -> dict[str, object]:
    projects = filters["projects"]
    selected_project = filters["selected_project"]
    selected_team = filters["selected_team"]
    selected_board_key = filters["selected_board_key"]
    from_dt = filters["from_dt"]
    selected_types = filters["selected_types"]
    selected_states = filters["selected_states"]

    diagnostics: dict[str, object] = {
        "projects_count": len(projects),
        "project_names": [project.get("name", "") for project in projects],
        "selected_project": selected_project,
        "selected_team": selected_team,
        "selected_board_key": selected_board_key,
        "project_teams_count": 0,
        "project_boards_count": 0,
        "board_columns_count": 0,
        "work_items_count": 0,
        "revisions_count": 0,
        "selected_types": selected_types,
        "selected_states": selected_states,
        "sanity_checks": [],
    }

    sanity_checks: list[dict[str, object]] = diagnostics["sanity_checks"]

    def add_check(step: str, status: str, details: str = "", count: int | None = None) -> None:
        sanity_checks.append(
            {
                "step": step,
                "status": status,
                "details": details,
                "count": count,
            }
        )

    if not selected_project:
        add_check("projects", "skipped", "Nenhum projeto selecionado.", len(projects))
        return diagnostics

    try:
        add_check("projects", "pass", "Projects carregados com sucesso.", len(projects))

        all_boards = _list_project_boards(client, selected_project)
        diagnostics["project_teams_count"] = len({board["team"] for board in all_boards})
        diagnostics["project_boards_count"] = len(all_boards)
        add_check("teams", "pass", f"Teams carregados para {selected_project}.", diagnostics["project_teams_count"])
        add_check("boards", "pass", f"Boards carregados para {selected_project}.", diagnostics["project_boards_count"])

        if selected_team:
            team_boards = [board for board in all_boards if board["team"] == selected_team]
        else:
            team_boards = all_boards

        diagnostics["selected_team_boards"] = len(team_boards)
        diagnostics["selected_team_board_labels"] = [board["label"] for board in team_boards]

        if not selected_board_key and team_boards:
            selected_board_key = team_boards[0]["key"]
            diagnostics["selected_board_key"] = selected_board_key

        if selected_board_key:
            selected_team_name, selected_board_name = selected_board_key.split("::", maxsplit=1)
            columns = client.get_board_columns(selected_project, selected_team_name, selected_board_name)
            diagnostics["board_columns_count"] = len(columns)
            diagnostics["board_columns"] = [column.get("name", "Unknown") for column in columns]
            add_check("board_columns", "pass", f"Colunas carregadas para {selected_board_name}.", diagnostics["board_columns_count"])

        if not selected_board_key:
            add_check("board_columns", "skipped", "Nenhum board selecionado.")

        work_item_ids = client.query_work_item_ids(
            selected_project,
            from_dt,
            filters["to_dt"],
            selected_types or DEFAULT_WORK_ITEM_TYPES,
            current_app.config["MAX_WORK_ITEMS"],
        )
        diagnostics["work_items_count"] = len(work_item_ids)
        diagnostics["work_item_ids"] = work_item_ids[:25]
        add_check("wiql", "pass", f"WIQL retornou work items para {selected_project}.", diagnostics["work_items_count"])

        revisions_count = 0
        for work_item_id in work_item_ids[:25]:
            revisions_count += len(client.get_work_item_revisions(work_item_id))
        diagnostics["revisions_count"] = revisions_count
        add_check("revisions", "pass", "Revisions lidas com sucesso.", diagnostics["revisions_count"])
    except AzureDevOpsResponseError as exc:
        diagnostics["error"] = str(exc)
        failed_step = "wiql" if "wiql" in str(exc).lower() else "azure"
        add_check(failed_step, "fail", str(exc))

    return diagnostics


def _compute_column_time_summary(metrics: dict[str, Any], selected_columns: list[str]) -> dict[str, object]:
    selected_rows = [
        item
        for item in metrics.get("items", [])
        if item.get("current_column") in selected_columns
    ]

    summary: dict[str, object] = {
        "count": 0,
        "average_cycle_days": 0.0,
        "average_age_days": 0.0,
    }

    if not selected_rows:
        return summary

    cycle_values = [float(item.get("cycle_time_days", 0.0)) for item in selected_rows]
    age_values = [float(item.get("current_age_days", 0.0)) for item in selected_rows]
    summary["count"] = len(selected_rows)
    summary["average_cycle_days"] = round(sum(cycle_values) / len(cycle_values), 2)
    summary["average_age_days"] = round(sum(age_values) / len(age_values), 2)
    return summary


def _build_azure_dashboard_context(request_args) -> dict[str, object]:
    client = _build_azure_client()
    now = datetime.now(timezone.utc)
    default_from = now - timedelta(days=90)

    from_dt = _parse_date_or_default(request_args.get("from"), default_from)
    to_dt = _parse_date_or_default(request_args.get("to"), now)
    if to_dt < from_dt:
        from_dt, to_dt = to_dt, from_dt

    selected_project = request_args.get("project", "")
    selected_team = request_args.get("team", "")
    selected_board_key = request_args.get("board", "")
    selected_types = [item.strip() for item in request_args.getlist("types") if item.strip()]
    selected_states = [item.strip() for item in request_args.getlist("states") if item.strip()]
    selected_aging_columns = [item.strip() for item in request_args.getlist("aging_columns") if item.strip()]
    available_types = list(DEFAULT_WORK_ITEM_TYPES)
    available_states: list[str] = []
    available_teams: list[str] = []
    available_aging_columns: list[str] = []
    clear_filters_url = ""
    preset_urls: dict[str, str] = {}
    aging_summary: dict[str, object] = {
        "count": 0,
        "average_cycle_days": 0.0,
        "average_age_days": 0.0,
    }
    filtered_column_aging: list[dict[str, object]] = []

    projects: list[dict] = []
    boards: list[dict] = []
    metrics: dict | None = None

    projects = client.get_projects()
    projects.sort(key=lambda p: p.get("name", "").lower())

    if not selected_project and projects:
        selected_project = projects[0]["name"]

    if selected_project:
        all_boards = _list_project_boards(client, selected_project)
        available_teams = sorted({board["team"] for board in all_boards})
        if not selected_team and available_teams:
            selected_team = available_teams[0]

        boards = [board for board in all_boards if not selected_team or board["team"] == selected_team]

    selected_board_key = _normalize_selection(boards, selected_board_key)

    if selected_project and selected_board_key:
        selected_team, selected_board = selected_board_key.split("::", maxsplit=1)
        try:
            columns = client.get_board_columns(selected_project, selected_team, selected_board)
        except requests.HTTPError:
            boards = _list_project_boards(client, selected_project)
            boards = [board for board in boards if not selected_team or board["team"] == selected_team]
            selected_board_key = _normalize_selection(boards, "")
            if not selected_board_key:
                raise
            selected_team, selected_board = selected_board_key.split("::", maxsplit=1)
            columns = client.get_board_columns(selected_project, selected_team, selected_board)
        state_to_column = {}
        for col in columns:
            column_name = col.get("name", "Unknown")
            for _, state in col.get("stateMappings", {}).items():
                state_to_column[state.lower()] = column_name

        item_ids = client.query_work_item_ids(
            selected_project,
            from_dt,
            to_dt,
            selected_types or DEFAULT_WORK_ITEM_TYPES,
            current_app.config["MAX_WORK_ITEMS"],
        )
        work_items = client.get_work_items_batch(item_ids)

        discovered_types = {
            item.get("fields", {}).get("System.WorkItemType", "").strip()
            for item in work_items
        }
        available_types = sorted([item_type for item_type in discovered_types if item_type])
        if not available_types:
            available_types = list(DEFAULT_WORK_ITEM_TYPES)

        discovered_states = {
            item.get("fields", {}).get("System.State", "").strip()
            for item in work_items
        }
        available_states = sorted([state for state in discovered_states if state])

        if selected_states:
            allowed_states = {state.lower() for state in selected_states}
            work_items = [
                item
                for item in work_items
                if item.get("fields", {}).get("System.State", "").lower() in allowed_states
            ]

        revisions_by_id = {}
        for item in work_items:
            item_id = item.get("id")
            if item_id is None:
                continue
            revisions_by_id[item_id] = client.get_work_item_revisions(item_id)

        metrics = build_dashboard_metrics(work_items, revisions_by_id, state_to_column, from_dt, to_dt)

        available_aging_columns = sorted(
            {
                item.get("current_column")
                for item in metrics.get("items", [])
                if item.get("current_column")
            }
        )
        if not selected_aging_columns:
            selected_aging_columns = list(available_aging_columns)

        if selected_aging_columns:
            selected_columns_set = set(selected_aging_columns)
            filtered_items_for_totals = [
                item
                for item in metrics.get("items", [])
                if item.get("current_column") in selected_columns_set
            ]
        else:
            filtered_items_for_totals = list(metrics.get("items", []))

        metrics["total_items"] = len(filtered_items_for_totals)
        metrics["completed_items"] = sum(
            1 for item in filtered_items_for_totals if item.get("is_completed")
        )

        aging_summary = _compute_column_time_summary(metrics, selected_aging_columns)
        filtered_column_aging = [
            row
            for row in metrics.get("charts", {}).get("column_aging", [])
            if row.get("column") in selected_aging_columns
        ]
        if not selected_aging_columns:
            filtered_column_aging = metrics.get("charts", {}).get("column_aging", [])

        base_params = {
            "project": selected_project,
            "team": selected_team,
            "board": selected_board_key,
            "types": selected_types,
            "states": selected_states,
            "aging_columns": selected_aging_columns,
        }
        clear_filters_url = _build_dashboard_url(project=selected_project, team=selected_team, board=selected_board_key)
        preset_urls = {
            "30": _build_dashboard_url(
                **base_params,
                **{
                    "from": (now - timedelta(days=30)).strftime("%Y-%m-%d"),
                    "to": now.strftime("%Y-%m-%d"),
                },
            ),
            "60": _build_dashboard_url(
                **base_params,
                **{
                    "from": (now - timedelta(days=60)).strftime("%Y-%m-%d"),
                    "to": now.strftime("%Y-%m-%d"),
                },
            ),
            "90": _build_dashboard_url(
                **base_params,
                **{
                    "from": (now - timedelta(days=90)).strftime("%Y-%m-%d"),
                    "to": now.strftime("%Y-%m-%d"),
                },
            ),
        }

    return {
        "client": client,
        "now": now,
        "from_dt": from_dt,
        "to_dt": to_dt,
        "selected_project": selected_project,
        "selected_team": selected_team,
        "selected_board_key": selected_board_key,
        "selected_types": selected_types,
        "selected_states": selected_states,
        "selected_aging_columns": selected_aging_columns,
        "available_types": available_types,
        "available_states": available_states,
        "available_teams": available_teams,
        "available_aging_columns": available_aging_columns,
        "clear_filters_url": clear_filters_url,
        "preset_urls": preset_urls,
        "aging_summary": aging_summary,
        "filtered_column_aging": filtered_column_aging,
        "projects": projects,
        "boards": boards,
        "metrics": metrics,
    }


@bp.route("/")
def index():
    user = session.get("user")
    if user:
        return redirect(url_for("routes.dashboard"))
    return render_template("index.html", admin_username=current_app.config["ADMIN_USERNAME"])


@bp.route("/login")
def login():
    if not current_app.config["GOOGLE_CLIENT_ID"] or not current_app.config["GOOGLE_CLIENT_SECRET"]:
        return render_template(
            "error.html",
            title="Google OAuth nao configurado",
            message="Defina GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET no .env e registre o URI de redirecionamento no Google Cloud.",
        )

    redirect_uri = _resolve_google_redirect_uri()
    return oauth.google.authorize_redirect(redirect_uri)


@bp.route("/admin/login", methods=["POST"])
def admin_login():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    expected_username = current_app.config["ADMIN_USERNAME"].strip()
    expected_password = current_app.config["ADMIN_PASSWORD"]

    if not expected_username or not expected_password:
        flash("Acesso admin nao configurado.", "error")
        return redirect(url_for("routes.index"))

    if not compare_digest(username, expected_username) or not compare_digest(password, expected_password):
        flash("Usuario ou senha de admin invalidos.", "error")
        return redirect(url_for("routes.index"))

    session["user"] = {
        "name": expected_username,
        "email": f"{expected_username}@local",
        "picture": "",
        "role": "admin",
    }
    flash("Autenticado como admin.", "success")
    return redirect(url_for("routes.dashboard"))


@bp.route("/auth/callback")
def auth_callback():
    token = oauth.google.authorize_access_token()
    user_info = token.get("userinfo")

    if not user_info:
        user_info = oauth.google.userinfo()

    if not user_info:
        return render_template(
            "error.html",
            title="Falha na autenticacao",
            message="Nao foi possivel obter dados do usuario no Google.",
        )

    allowed_domain = current_app.config["ALLOWED_EMAIL_DOMAIN"].strip().lower()
    email = user_info.get("email", "")
    if allowed_domain and not email.lower().endswith(f"@{allowed_domain}"):
        return render_template(
            "error.html",
            title="Acesso negado",
            message=f"Somente emails do dominio {allowed_domain} sao permitidos.",
        )

    session["user"] = {
        "name": user_info.get("name", "Usuario"),
        "email": email,
        "picture": user_info.get("picture", ""),
    }
    return redirect(url_for("routes.dashboard"))


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("routes.index"))


@bp.route("/azure-diagnostics")
@login_required
def azure_diagnostics():
    azure_error = _azure_config_error()
    if azure_error:
        return render_template(
            "error.html",
            title="Azure DevOps nao configurado",
            message=azure_error,
        )

    client = _build_azure_client()

    try:
        filters = _resolve_dashboard_filters(client, request.args)
        diagnostics = _collect_azure_diagnostics(client, filters)
        if diagnostics.get("error"):
            flash(str(diagnostics["error"]), "error")
    except AzureDevOpsResponseError as exc:
        flash(str(exc), "error")
        filters = {
            "selected_project": request.args.get("project", ""),
            "selected_team": request.args.get("team", ""),
            "selected_board_key": request.args.get("board", ""),
            "selected_types": request.args.getlist("types"),
            "selected_states": request.args.getlist("states"),
            "from_dt": _parse_date_or_default(request.args.get("from"), datetime.now(timezone.utc) - timedelta(days=90)),
            "to_dt": _parse_date_or_default(request.args.get("to"), datetime.now(timezone.utc)),
            "projects": [],
            "boards": [],
            "available_teams": [],
        }
        diagnostics = {
            "projects_count": 0,
            "project_names": [],
            "selected_project": filters["selected_project"],
            "selected_team": filters["selected_team"],
            "selected_board_key": filters["selected_board_key"],
            "project_teams_count": 0,
            "project_boards_count": 0,
            "board_columns_count": 0,
            "work_items_count": 0,
            "revisions_count": 0,
            "selected_types": filters["selected_types"],
            "selected_states": filters["selected_states"],
        }

    return render_template(
        "azure_diagnostics.html",
        user=session.get("user"),
        filters=filters,
        diagnostics=diagnostics,
        clear_filters_url=_build_diagnostics_url(project=filters["selected_project"], team=filters["selected_team"], board=filters["selected_board_key"]),
        dashboard_url=_build_dashboard_url(
            project=filters["selected_project"],
            team=filters["selected_team"],
            board=filters["selected_board_key"],
            types=filters["selected_types"],
            states=filters["selected_states"],
            **{
                "from": filters["from_dt"].strftime("%Y-%m-%d"),
                "to": filters["to_dt"].strftime("%Y-%m-%d"),
            },
        ),
    )


@bp.route("/dashboard")
@login_required
def dashboard():
    azure_error = _azure_config_error()
    if azure_error:
        return render_template(
            "error.html",
            title="Azure DevOps nao configurado",
            message=azure_error,
        )

    try:
        context = _build_azure_dashboard_context(request.args)
    except requests.HTTPError as exc:
        flash(f"Erro na API do Azure DevOps: {exc}", "error")
        context = {
            "projects": [],
            "boards": [],
            "selected_team": request.args.get("team", ""),
            "available_teams": [],
            "selected_project": request.args.get("project", ""),
            "selected_board_key": request.args.get("board", ""),
            "selected_types": request.args.getlist("types"),
            "selected_states": request.args.getlist("states"),
            "selected_aging_columns": request.args.getlist("aging_columns"),
            "available_types": list(DEFAULT_WORK_ITEM_TYPES),
            "available_states": [],
            "available_aging_columns": [],
            "aging_summary": {"count": 0, "average_cycle_days": 0.0, "average_age_days": 0.0},
            "clear_filters_url": "",
            "preset_urls": {},
            "from_dt": _parse_date_or_default(request.args.get("from"), datetime.now(timezone.utc) - timedelta(days=90)),
            "to_dt": _parse_date_or_default(request.args.get("to"), datetime.now(timezone.utc)),
            "metrics": None,
            "filtered_column_aging": [],
        }
    except AzureDevOpsResponseError as exc:
        flash(str(exc), "error")
        context = {
            "projects": [],
            "boards": [],
            "selected_team": request.args.get("team", ""),
            "available_teams": [],
            "selected_project": request.args.get("project", ""),
            "selected_board_key": request.args.get("board", ""),
            "selected_types": request.args.getlist("types"),
            "selected_states": request.args.getlist("states"),
            "selected_aging_columns": request.args.getlist("aging_columns"),
            "available_types": list(DEFAULT_WORK_ITEM_TYPES),
            "available_states": [],
            "available_aging_columns": [],
            "aging_summary": {"count": 0, "average_cycle_days": 0.0, "average_age_days": 0.0},
            "clear_filters_url": "",
            "preset_urls": {},
            "from_dt": _parse_date_or_default(request.args.get("from"), datetime.now(timezone.utc) - timedelta(days=90)),
            "to_dt": _parse_date_or_default(request.args.get("to"), datetime.now(timezone.utc)),
            "metrics": None,
            "filtered_column_aging": [],
        }

    context["user"] = session.get("user")
    return render_template("dashboard.html", **context)


@bp.route("/column-time-details")
@login_required
def column_time_details():
    azure_error = _azure_config_error()
    if azure_error:
        return render_template(
            "error.html",
            title="Azure DevOps nao configurado",
            message=azure_error,
        )

    try:
        context = _build_azure_dashboard_context(request.args)
    except requests.HTTPError as exc:
        flash(f"Erro na API do Azure DevOps: {exc}", "error")
        context = {
            "projects": [],
            "boards": [],
            "selected_team": request.args.get("team", ""),
            "available_teams": [],
            "selected_project": request.args.get("project", ""),
            "selected_board_key": request.args.get("board", ""),
            "selected_types": request.args.getlist("types"),
            "selected_states": request.args.getlist("states"),
            "selected_aging_columns": request.args.getlist("aging_columns"),
            "available_types": list(DEFAULT_WORK_ITEM_TYPES),
            "available_states": [],
            "available_aging_columns": [],
            "aging_summary": {"count": 0, "average_cycle_days": 0.0, "average_age_days": 0.0},
            "clear_filters_url": "",
            "preset_urls": {},
            "from_dt": _parse_date_or_default(request.args.get("from"), datetime.now(timezone.utc) - timedelta(days=90)),
            "to_dt": _parse_date_or_default(request.args.get("to"), datetime.now(timezone.utc)),
            "metrics": None,
            "filtered_column_aging": [],
        }
    except AzureDevOpsResponseError as exc:
        flash(str(exc), "error")
        context = {
            "projects": [],
            "boards": [],
            "selected_team": request.args.get("team", ""),
            "available_teams": [],
            "selected_project": request.args.get("project", ""),
            "selected_board_key": request.args.get("board", ""),
            "selected_types": request.args.getlist("types"),
            "selected_states": request.args.getlist("states"),
            "selected_aging_columns": request.args.getlist("aging_columns"),
            "available_types": list(DEFAULT_WORK_ITEM_TYPES),
            "available_states": [],
            "available_aging_columns": [],
            "aging_summary": {"count": 0, "average_cycle_days": 0.0, "average_age_days": 0.0},
            "clear_filters_url": "",
            "preset_urls": {},
            "from_dt": _parse_date_or_default(request.args.get("from"), datetime.now(timezone.utc) - timedelta(days=90)),
            "to_dt": _parse_date_or_default(request.args.get("to"), datetime.now(timezone.utc)),
            "metrics": None,
            "filtered_column_aging": [],
        }

    context["user"] = session.get("user")
    context["detail_mode"] = True
    context["column_time_link"] = url_for("routes.column_time_details", **request.args)
    return render_template("column_time_details.html", **context)
