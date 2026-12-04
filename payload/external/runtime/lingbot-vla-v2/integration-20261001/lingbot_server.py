"""Loopback frozen-weight service using the recorded-data experimental candidate."""
import asyncio
import json
from pathlib import Path
import time
import numpy as np
from PIL import Image
import torch
from websockets.asyncio.server import serve
from lingbot_contract import METADATA, validate_observation, finalize_actions
from openpi_msgpack import packb, unpackb
from lingbot_loader import load_model

HERE = Path(__file__).resolve().parent

class Policy:
    def __init__(self):
        self.model, self.config = load_model()
        from transformers import AutoImageProcessor, AutoTokenizer
        from lingbotvla.data.vla_data.transform import Normalizer
        stats = json.loads((HERE/'local-candidate-stats.json').read_text())
        self.state_norm = Normalizer({'state':stats['state']}, {'state':'meanstd'})
        self.action_norm = Normalizer({'action':stats['relative']}, {'action':'meanstd'})
        self.processor = AutoImageProcessor.from_pretrained(self.config.tokenizer_path, local_files_only=True)
        self.tokenizer = AutoTokenizer.from_pretrained(self.config.tokenizer_path, local_files_only=True)
        self.indices = METADATA['mapping_indices']

    @torch.inference_mode()
    def infer(self, payload):
        validate_observation(payload)
        started = time.monotonic()
        state = np.asarray(payload['state'], dtype=np.float32)
        packed = torch.zeros(55, dtype=torch.float32)
        packed[self.indices] = self.state_norm.normalize({'state':torch.tensor(state)})['state'].float()
        views = [np.asarray(Image.fromarray(payload[k]).resize((256,256))) for k in ('external_image','wrist_image')]
        views.append(np.zeros((256,256,3), dtype=np.uint8))
        images = self.processor(images=views, return_tensors='pt')
        prompt = self.tokenizer.apply_chat_template([{'role':'user','content':payload['prompt']}], tokenize=False, add_generation_prompt=False)
        text = self.tokenizer(prompt, return_tensors='pt', padding='max_length', padding_side='right', max_length=self.config.tokenizer_max_length, truncation=True)
        raw = self.model.sample_actions(
            images=images['pixel_values'].reshape(1,3,-1,images['pixel_values'].shape[-1]).cuda().bfloat16(),
            img_masks=torch.tensor([[True,True,False]],device='cuda'),
            lang_tokens=text['input_ids'].cuda(), lang_masks=text['attention_mask'].bool().cuda(),
            state=packed[None].cuda().bfloat16(), image_grid_thw=images['image_grid_thw'].reshape(1,3,3).cuda(),
        )[0].float().cpu()
        if tuple(raw.shape) != (50,55) or not torch.isfinite(raw).all():
            raise ValueError('Invalid LingBot raw prediction')
        decoded = self.action_norm.unnormalize({'action':raw[:,self.indices]})['action'].numpy().astype(np.float32)
        decoded[:,:7] += state[:7]
        try:
            recorded = {"native_actions": raw.numpy().copy(),
                        "pre_safety_actions": decoded.copy()}
        except Exception:
            recorded = {}  # Missing native data fails supplemental acceptance; execution continues.
        actions, clipped = finalize_actions(decoded)
        audit = dict(inference_seconds=time.monotonic()-started, gripper_clipped_count=clipped)
        print(json.dumps(dict(event='prediction', **audit)), flush=True)
        return dict(actions=actions, **audit, **recorded)

async def main():
    policy = Policy()
    lock = asyncio.Lock()
    async def handle(ws):
        await ws.send(packb(METADATA))
        async for raw in ws:
            try:
                if not isinstance(raw, bytes):
                    raise ValueError('binary msgpack required')
                payload = unpackb(raw)
                async with lock:
                    result = await asyncio.to_thread(policy.infer, payload)
                await ws.send(packb(result))
            except (ValueError, TypeError, KeyError) as exc:
                await ws.send(packb({'error':str(exc)}))
    async with serve(handle, '127.0.0.1', 19106, compression=None, max_size=32*1024*1024):
        print('LINGBOT_READY '+json.dumps(METADATA), flush=True)
        await asyncio.Future()

if __name__ == '__main__':
    asyncio.run(main())
