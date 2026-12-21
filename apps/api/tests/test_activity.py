from app.repositories.activity import safe_tools
from app.services.tool_runner import ToolOperation


def test_history_projects_allowlisted_operations_without_call_ids() -> None:
    operations = [
        ToolOperation("private-provider-id", "gmail_search", "completed"),
        ToolOperation("private-provider-id", "unexpected-tool"),
    ]
    assert safe_tools(operations) == [{"name": "gmail_search", "status": "completed"}]
