"""Preserve the deployed experimental Franka LingBot wire contract.

This is a site extension, not an upstream-supported Franka model recipe.
No hardware or model process is started by construction.
"""
import asyncio
from collections.abc import Mapping
from urllib.parse import urlsplit

import msgpack
import numpy as np
from websockets.asyncio.client import connect

from colosseum_policy_server.model_adapters.observation import _rgb, _state
from colosseum_policy_server.numpy_wire import _msgpack_default, _msgpack_object

URL = 'https://huggingface.co/robbyant/lingbot-vla-v2-6b'
REVISION = '11c703bf6a5c1f45b3b69168482da11fdbba53d7'
PROFILE = 'lingbot-v2-franka-local-relative-experimental-v1'
EXPECTED_METADATA = dict(checkpoint='robbyant/lingbot-vla-v2-6b', revision=REVISION,
    runtime_profile=PROFILE, action_space='joint_position', action_dim=8,
    control_hz=15, max_horizon=25, experimental=True, native_control_hz=30,
    native_horizon=50, temporal_stride=2, gripper_postprocess='clip_0_1',
    mapping_indices=[0, 1, 2, 3, 4, 5, 6, 28])


class LingBotAdapter:
    supported_robot_types = ('franka',)

    def __init__(self, options):
        # Keep this model's verified camera roles; do not inherit other models'
        # generic DROID image defaults.
        pass

    def validate(self, model):
        if (model.backend_options.get('adapter') != 'lingbot_vla_v2' or
                (model.url, model.revision, model.backend_options.get('runtime_profile'),
                 model.action_space, model.action_dim, model.control_hz, model.max_horizon) !=
                (URL, REVISION, PROFILE, 'joint_position', 8, 15, 25)):
            raise ValueError('LingBot local checkpoint/action contract mismatch')
        endpoint = urlsplit(model.endpoint)
        if (endpoint.scheme != 'ws' or endpoint.hostname not in ('127.0.0.1', 'localhost', '::1')
                or endpoint.port is None or endpoint.username or endpoint.password):
            raise ValueError('LingBot endpoint must be a loopback WebSocket')

    async def infer(self, model, observation):
        from colosseum_policy_server.action_recording import snapshot
        snapshot(self, {})
        self.validate(model)
        images = {image.sensor_id: image for image in observation.sensors}
        payload = dict(
            external_image=_rgb(images.get('left_image'), 'left_image'),
            wrist_image=_rgb(images.get('head_image'), 'head_image'),
            state=np.concatenate((_state(observation, 'joint_position', (7,)),
                                  _state(observation, 'gripper_position', (1,)))).astype(np.float32),
            prompt=observation.instruction)
        async with connect(model.endpoint, proxy=None, compression=None, max_size=32*1024*1024,
                           open_timeout=30, close_timeout=5) as socket:
            greeting = self._unpack(await asyncio.wait_for(socket.recv(), 30))
            if not isinstance(greeting, Mapping) or any(greeting.get(k) != v for k, v in EXPECTED_METADATA.items()):
                raise ValueError('LingBot service metadata mismatch')
            await socket.send(msgpack.packb(payload, default=_msgpack_default))
            response = self._unpack(await asyncio.wait_for(socket.recv(), 180))
        if not isinstance(response, Mapping) or 'error' in response or 'actions' not in response:
            raise ValueError('LingBot service did not return actions')
        snapshot(self, response, greeting=greeting)
        actions = np.asarray(response['actions'], dtype=np.float32)
        if actions.ndim != 2 or not 1 <= len(actions) <= 25 or actions.shape[1] != 8 or not np.isfinite(actions).all():
            raise ValueError('LingBot actions must be finite (1..25,8)')
        if np.any((actions[:, 7] < 0) | (actions[:, 7] > 1)):
            raise ValueError('LingBot gripper actions must be in [0,1]')
        return actions

    @staticmethod
    def _unpack(value):
        if not isinstance(value, bytes):
            raise ValueError('LingBot requires binary MessagePack')
        return msgpack.unpackb(value, object_hook=_msgpack_object, raw=False, strict_map_key=False)
