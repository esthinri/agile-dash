import base64
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests


class AzureDevOpsResponseError(RuntimeError):
    pass


class AzureDevOpsClient:
    def __init__(self, organization: str, pat: str, api_version: str = "7.1") -> None:
        self.organization = organization
        self.api_version = api_version
        token = base64.b64encode(f":{pat}".encode("utf-8")).decode("utf-8")
        self.headers = {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
        }
        self.base_url = f"https://dev.azure.com/{organization}"

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = requests.get(url, headers=self.headers, params=params, timeout=60)
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            raise AzureDevOpsResponseError(self._format_http_error(response, url)) from exc
        return self._decode_json(response, url)

    def _post(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = requests.post(url, headers=self.headers, json=payload, timeout=60)
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            raise AzureDevOpsResponseError(self._format_http_error(response, url)) from exc
        return self._decode_json(response, url)

    def _format_http_error(self, response: requests.Response, url: str) -> str:
        snippet = response.text.strip().replace("\n", " ")[:300]
        content_type = response.headers.get("Content-Type", "unknown")
        return (
            f"Azure DevOps request failed for {url} "
            f"(status={response.status_code}, content_type={content_type}, body={snippet!r})"
        )

    def _decode_json(self, response: requests.Response, url: str) -> dict[str, Any]:
        try:
            return response.json()
        except ValueError as exc:
            snippet = response.text.strip().replace("\n", " ")[:300]
            content_type = response.headers.get("Content-Type", "unknown")
            raise AzureDevOpsResponseError(
                f"Azure DevOps returned non-JSON content for {url} "
                f"(status={response.status_code}, content_type={content_type}, body={snippet!r})"
            ) from exc

    def get_projects(self) -> list[dict[str, Any]]:
        url = f"{self.base_url}/_apis/projects"
        data = self._get(url, params={"api-version": self.api_version})
        return data.get("value", [])

    def get_teams(self, project_name: str) -> list[dict[str, Any]]:
        project = quote(project_name, safe="")
        url = f"{self.base_url}/_apis/projects/{project}/teams"
        data = self._get(url, params={"api-version": self.api_version})
        return data.get("value", [])

    def get_boards(self, project_name: str, team_name: str) -> list[dict[str, Any]]:
        project = quote(project_name, safe="")
        team = quote(team_name, safe="")
        url = f"{self.base_url}/{project}/{team}/_apis/work/boards"
        data = self._get(url, params={"api-version": self.api_version})
        return data.get("value", [])

    def get_board_columns(self, project_name: str, team_name: str, board_name: str) -> list[dict[str, Any]]:
        project = quote(project_name, safe="")
        team = quote(team_name, safe="")
        board = quote(board_name, safe="")
        url = f"{self.base_url}/{project}/{team}/_apis/work/boards/{board}/columns"
        data = self._get(url, params={"api-version": self.api_version})
        return data.get("value", [])

    def query_work_item_ids(
        self,
        project_name: str,
        from_dt: datetime,
        to_dt: datetime,
        work_item_types: list[str],
        max_items: int,
    ) -> list[int]:
        types = ", ".join([f"'{wit}'" for wit in work_item_types])
        from_date = from_dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
        to_date = to_dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
        escaped_project = project_name.replace("'", "''")
        wiql = {
            "query": (
                "SELECT [System.Id] FROM WorkItems "
                f"WHERE [System.TeamProject] = '{escaped_project}' "
                f"AND [System.WorkItemType] IN ({types}) "
                f"AND [System.ChangedDate] >= '{from_date}' "
                f"AND [System.ChangedDate] <= '{to_date}' "
                "ORDER BY [System.ChangedDate] DESC"
            )
        }
        project = quote(project_name, safe="")
        url = f"{self.base_url}/{project}/_apis/wit/wiql"
        data = self._post(url + f"?api-version={self.api_version}", wiql)
        ids = [item["id"] for item in data.get("workItems", [])]
        return ids[:max_items]

    def get_work_items_batch(self, ids: list[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        url = f"{self.base_url}/_apis/wit/workitemsbatch?api-version={self.api_version}"
        payload = {
            "ids": ids,
            "fields": [
                "System.Id",
                "System.Title",
                "System.WorkItemType",
                "System.State",
                "System.CreatedDate",
                "System.ChangedDate",
            ],
        }
        data = self._post(url, payload)
        return data.get("value", [])

    def get_work_item_revisions(self, work_item_id: int) -> list[dict[str, Any]]:
        url = f"{self.base_url}/_apis/wit/workItems/{work_item_id}/revisions"
        data = self._get(url, params={"api-version": self.api_version, "$top": 200})
        return data.get("value", [])
