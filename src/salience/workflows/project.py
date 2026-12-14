"""Durable delivery of an approved private queue operation. No media in history."""
import asyncio
from datetime import timedelta
from threading import Event

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError


class ProjectActivities:
    def __init__(self, host):
        self.host = host

    @activity.defn(name="salience.creative.project")
    async def execute(self, command: dict) -> dict:
        stop = Event()
        task = asyncio.create_task(asyncio.to_thread(self.host.execute, command, stop))
        try:
            while not task.done():
                activity.heartbeat()
                await asyncio.wait({task}, timeout=2)
            job = task.result()
            if job["status"] == "running":
                raise RuntimeError("another delivery is active")
            return {k: job[k] for k in ("status", "attempts", "result")}
        except asyncio.CancelledError:
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
            raise
        except PermissionError:
            raise ApplicationError("project authorization denied", type="ProjectDenied", non_retryable=True) from None
        except Exception:
            raise ApplicationError("project delivery unavailable", type="ProjectDeliveryError") from None


@workflow.defn
class ProjectJobWorkflow:
    @workflow.run
    async def run(self, command: dict) -> dict:
        return await workflow.execute_activity(
            "salience.creative.project", command, start_to_close_timeout=timedelta(hours=1),
            heartbeat_timeout=timedelta(seconds=15),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )
