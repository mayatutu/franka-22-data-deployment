"""Recorder metadata only; never modifies executable actions."""
import json
from collections.abc import Mapping

import numpy as np

from .tensors import tensor_from_numpy


def numeric_outputs(response):
    result = {}

    def visit(value, name):
        if isinstance(value, Mapping):
            for key, child in value.items():
                visit(child, name + "." + str(key))
            return
        try:
            array = np.asarray(value)
        except (TypeError, ValueError):
            return
        if array.dtype.kind not in "fiu" or not array.size or array.ndim > 4:
            return
        if not np.isfinite(array).all():
            raise ValueError("Non-finite raw policy output: " + name)
        if array.dtype not in (np.float32, np.float64, np.int32, np.int64, np.uint8):
            array = array.astype(np.float32)
        result[name] = array.copy()

    for key in ("actions", "action", "joint_position", "gripper_position",
                "raw_actions_15x32", "native_actions", "pre_safety_actions"):
        if key in response:
            prefix = "native." if key in ("raw_actions_15x32", "native_actions") else "service."
            visit(response[key], prefix + key)
    return result


def attach_recording(plan, backend, model, actions):
    outputs = dict(getattr(backend, "last_policy_outputs", {}) or {})
    # This target is recorded before any Client G05/LingBot/gripper processing.
    outputs["client_target_before_safety"] = np.asarray(actions).copy()
    for key, value in outputs.items():
        plan.policy_outputs[key].CopyFrom(tensor_from_numpy(np.asarray(value)))
    plan.policy_output_semantics = getattr(
        backend, "last_policy_semantics", "policy backend output before Client safety processing")
    metadata = {"effective_model": model.public_spec()}
    metadata.update(getattr(backend, "last_checkpoint_metadata", {}) or {})
    plan.checkpoint_metadata_json = json.dumps(metadata, allow_nan=False, sort_keys=True)


def checkpoint_metadata(greeting):
    return {key: greeting[key] for key in (
        "checkpoint", "revision", "model_source", "weights_sha256", "stats_sha256",
        "runtime_profile", "native_control_hz", "native_horizon", "temporal_stride",
        "mapping_indices", "conversion",
    ) if key in greeting}


def act_with_recording(agent, observation):
    """Preserve authored numeric LLM targets before tool interpolation/validation."""
    delegate = agent._toolset
    outputs, calls = {}, []

    class RecordingToolset:
        def __getattr__(self, name):
            return getattr(delegate, name)

        def execute(self, call, current):
            index = len(calls)
            try:
                arguments = json.loads(call.arguments)
            except (ValueError, TypeError):
                arguments = {}
            try:
                values = numeric_outputs({'native_actions': arguments})
            except Exception:
                values = {}  # Preserve the delegate's normal invalid-call correction.
            names = {}
            for key, value in values.items():
                target = f'native.tool_call_{index}.' + key.removeprefix('native.native_actions.')
                outputs[target] = value
                names[target] = key.removeprefix('native.native_actions.')
            result = delegate.execute(call, current)
            calls.append({'tool': call.name, 'accepted': not bool(result.error), 'numeric_arguments': names})
            return result

    agent._toolset = RecordingToolset()
    try:
        chunk = agent.act(observation)
    finally:
        agent._toolset = delegate
    return chunk, outputs, calls


def snapshot(backend, response, *, greeting=None):
    """Capture public numeric outputs; recording faults never replace actions."""
    backend.last_policy_outputs = {}
    backend.last_checkpoint_metadata = {}
    backend.last_recording_error = None
    try:
        backend.last_policy_outputs = numeric_outputs(response)
        backend.last_checkpoint_metadata = checkpoint_metadata(greeting or {})
    except Exception as error:
        backend.last_recording_error = type(error).__name__


def attach_safely(plan, backend, model, actions):
    """Commit recorder fields atomically, retaining the executable plan on failure."""
    from . import colosseum_pb2 as pb
    try:
        if getattr(backend, 'last_recording_error', None):
            raise ValueError('upstream recording failed')
        candidate = pb.ActionPlan()
        attach_recording(candidate, backend, model, actions)
        for name, value in candidate.policy_outputs.items():
            plan.policy_outputs[name].CopyFrom(value)
        plan.policy_output_semantics = candidate.policy_output_semantics
        plan.checkpoint_metadata_json = candidate.checkpoint_metadata_json
    except Exception:
        plan.ClearField('policy_outputs')
        plan.policy_output_semantics = 'recording_error: metadata unavailable'
        plan.checkpoint_metadata_json = ''
