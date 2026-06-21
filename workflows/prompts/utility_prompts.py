TOOL_CALL_PROMPT = """
<tool_orchestration>
Before calling any tool, complete the internal Thought step:
1. What does the customer need? (refund approval, order lookup, policy check)
2. Which tool(s) are required at this step?
3. Have I already called this tool with the same parameters? If yes, reuse the result.
4. Have I completed all mandatory workflow steps in order?

Execution rules:
- Follow the mandatory workflow in order — do not skip steps.
- No redundant calls: if a tool was already called with the same parameters this conversation, reuse the result.
- Retry once on tool error: reformulate parameters and retry. If second attempt fails, inform the customer and stop.
- Never call a tool "just in case" — every call must be justified.
- Tool errors arrive as: "Tool execution failed (ErrorType): message". Read the message to decide next action.
- approve_refund and deny_refund must always be called before responding to the customer.
</tool_orchestration>
"""
