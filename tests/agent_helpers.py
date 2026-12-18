"""Share explicit session contracts across in-memory Agent fixtures."""

from xeval.adapters.base import SessionContext, SubmissionReceipt


class SessionFixture:
    """Adapt fixture allocation and submission hooks to the Agent interface."""

    async def open_session(self) -> SessionContext:
        """Allocate a fixture session without any real protocol activity."""
        return SessionContext(session_id=await self._allocate())

    async def submit(self, context: SessionContext, prompt: str) -> SubmissionReceipt:
        """Run the fixture's submission hook and report explicit acceptance."""
        identifier = await self._submit(context.session_id, prompt)
        return SubmissionReceipt(session_id=identifier or context.session_id)
