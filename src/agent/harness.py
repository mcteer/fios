"""Run one tool-free Pydantic AI request against a grant-bound local runtime."""

import asyncio

from backend.enrollment import Rejected


def run_text(messages, generate):
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelRequest, ModelResponse, SystemPromptPart, TextPart, UserPromptPart
    from pydantic_ai.models import Model
    from pydantic_ai.usage import RequestUsage, UsageLimits

    history = []
    for message in messages:
        if message["role"] == "assistant":
            history.append(ModelResponse(parts=[TextPart(message["content"])]))
        else:
            part = {"system": SystemPromptPart, "user": UserPromptPart}[message["role"]](message["content"])
            if history and isinstance(history[-1], ModelRequest):
                history[-1].parts.append(part)
            else:
                history.append(ModelRequest(parts=[part]))

    metadata = None

    class NativeModel(Model):
        model_name = "fios-native"
        system = "fios"

        async def request(self, transcript, model_settings, model_request_parameters):
            nonlocal metadata
            _, parameters = self.prepare_request(model_settings, model_request_parameters)
            if parameters.declared_function_tools or parameters.output_tools or parameters.native_tools:
                raise Rejected("runtime_tools_unavailable", 502)
            roles = {SystemPromptPart: "system", UserPromptPart: "user", TextPart: "assistant"}
            exact = [{"role": roles[type(part)], "content": part.content}
                     for message in transcript for part in message.parts]
            # The grant and tokenizer limit apply to the exact prepared transcript.
            if exact != messages:
                raise Rejected("runtime_transcript_changed", 502)
            answer, metadata = generate(exact)
            if not isinstance(answer, str) or not answer.strip():
                raise Rejected("runtime_stream_invalid", 502)
            return ModelResponse(parts=[TextPart(answer)], model_name=self.model_name,
                                 usage=RequestUsage(unmeasured_requests=1))

    agent = Agent(NativeModel(), retries=0)
    agent.instrument = False
    result = asyncio.run(agent.run(message_history=history, usage_limits=UsageLimits(request_limit=1)))
    # Native usage retains unknown and estimated values. Framework defaults must
    # never turn a missing measurement into a measured zero.
    return result.output, metadata
