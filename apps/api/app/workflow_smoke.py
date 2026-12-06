import asyncio
from argparse import ArgumentParser
from uuid import uuid4

from pydantic import ValidationError

from app.api.llm import FAILURES
from app.core.llm import configured_llm
from app.core.settings import Settings
from app.schemas.llm import GenerationError, GenerationRequest
from app.services.tool_runner import WorkflowCompletion


def verified(workflow: WorkflowCompletion) -> bool:
    executed = [
        (step, call, result)
        for step, exchange in enumerate(workflow.history)
        for call, result in zip(exchange.assistant.calls, exchange.results, strict=True)
    ]
    calculations = [entry for entry in executed if entry[1].name == "calculate"]
    clocks = [
        result.output.get("utc") for _, call, result in executed if call.name == "get_current_time"
    ]
    if len(executed) != 3 or len(calculations) != 2 or len(clocks) != 1:
        return False

    (utc,) = clocks
    (first_step, first, first_result), (second_step, second, second_result) = calculations
    first_value = first_result.output.get("value")
    return (
        first_step < second_step
        and first.call_id != second.call_id
        and first.arguments.get("operator") == "add"
        and (first.arguments.get("left"), first.arguments.get("right")) in ((23, 19), (19, 23))
        and first_value == 42
        and second.arguments.get("operator") == "multiply"
        and (second.arguments.get("left"), second.arguments.get("right"))
        in ((first_value, 3), (3, first_value))
        and second_result.output.get("value") == 126
        and isinstance(utc, str)
        and utc.endswith("+00:00")
        and workflow.response.text.strip() == "126"
    )


async def smoke() -> None:
    settings = Settings()
    if settings.demo_mode:
        raise SystemExit("Disable demo mode before running a live Gemini smoke.")
    async with configured_llm(settings) as service:
        if service is None:
            raise SystemExit("Set OPSPILOT_GEMINI_API_KEY and OPSPILOT_GEMINI_MODEL to opt in.")
        workflow = await service.run_workflow(
            uuid4(),
            GenerationRequest(
                prompt=(
                    "Call calculate to add 23 and 19, and call get_current_time once. "
                    "After receiving the addition result, use its value as an operand in a "
                    "separate calculate multiplication by 3. Reply only with the final digits."
                )
            ),
        )
    if not verified(workflow):
        raise SystemExit(
            "Workflow smoke did not verify dependent calculator and UTC clock results."
        )
    print(
        "Verified dependent calculator executions, the UTC clock, and the final synthetic answer."
    )


def main() -> None:
    parser = ArgumentParser(description="Run an opt-in multi-step Gemini workflow smoke test.")
    parser.add_argument("--live", action="store_true", help="Send a synthetic prompt to Google.")
    if not parser.parse_args().live:
        parser.error("Pass --live to send a synthetic request to Google.")
    try:
        asyncio.run(smoke())
    except ValidationError:
        raise SystemExit("Invalid Gemini or application configuration.") from None
    except GenerationError as error:
        _, code, _ = FAILURES[error.code]
        raise SystemExit(f"Workflow smoke failed ({code}).") from None


if __name__ == "__main__":
    main()
