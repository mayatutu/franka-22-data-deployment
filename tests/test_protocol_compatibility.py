import os
"""Descriptor and wire checks without importing a runtime or connecting devices."""
import ast
from pathlib import Path
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

ROOT = Path(__file__).resolve().parents[1]

def descriptor(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute) and n.func.attr == "AddSerializedFile")
    return descriptor_pb2.FileDescriptorProto.FromString(ast.literal_eval(call.args[0]))

def source(side, pkg, baseline=False):
    base = ROOT / "base" if baseline else Path(os.environ['FRANKA22_TEST_PAYLOAD'])
    return base / side / "src" / pkg / "colosseum_pb2.py"

def plan_type(desc):
    pool = descriptor_pool.DescriptorPool()
    pool.Add(desc)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName("colosseum.v1.ActionPlan"))

def test_only_additive_recording_fields():
    before = descriptor(source("client", "colosseum_client", True))
    after = descriptor(source("client", "colosseum_client"))
    old = next(m for m in before.message_type if m.name == "ActionPlan")
    new = next(m for m in after.message_type if m.name == "ActionPlan")
    assert list(new.field[:len(old.field)]) == list(old.field)
    assert [(f.name, f.number) for f in new.field[len(old.field):]] == [
        ("policy_outputs", 8), ("policy_output_semantics", 9), ("checkpoint_metadata_json", 10)]
    new.CopyFrom(old)
    assert after == before

def test_client_policy_descriptors_and_proto_equal():
    assert descriptor(source("client", "colosseum_client")) == descriptor(source("policy", "colosseum_policy_server"))
    assert (Path(os.environ['FRANKA22_TEST_PAYLOAD']) / 'client/proto/colosseum.proto').read_bytes() == (Path(os.environ['FRANKA22_TEST_PAYLOAD']) / 'policy/proto/colosseum.proto').read_bytes()

def test_legacy_and_extended_wire_roundtrip():
    old = plan_type(descriptor(source("client", "colosseum_client", True)))
    new = plan_type(descriptor(source("client", "colosseum_client")))
    legacy = old(plan_id=17, start_step=3, control_hz=15)
    legacy.actions.shape.extend([1, 8]); legacy.actions.dtype = 1; legacy.actions.data = bytes(range(32))
    extended = new.FromString(legacy.SerializeToString())
    assert extended.actions.SerializeToString() == legacy.actions.SerializeToString()
    extended.policy_outputs["native.test"].CopyFrom(extended.actions)
    extended.policy_output_semantics = "fixture native output"
    extended.checkpoint_metadata_json = '{"revision":"fixture"}'
    decoded = old.FromString(extended.SerializeToString())
    assert decoded.actions == legacy.actions
    restored = new.FromString(decoded.SerializeToString())
    assert restored == extended
