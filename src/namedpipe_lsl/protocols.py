"""Protocol strategies for pipe sessions, protobuf decoding, and LSL metadata."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from struct import Struct
from typing import Literal

import numpy as np
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError, Message
from numpy.typing import NDArray

Protocol = Literal["cli", "motorbci"]
LENGTH = Struct("<I")
CLI_MAX_BYTES = 1024 * 1024
CLI_DIAGNOSTICS = (
    "schema_version", "profile_id", "profile_sha256", "sequence", "host_monotonic_ns",
    "device_timestamp_100us", "sdk_sequence", "sdk_dropped_batches", "pipe_dropped_frames",
    "sdk_dropped_events", "host_dropped_events", "channel_mapping_generation",
)


class ProtocolError(ValueError):
    """A frame or its contents do not conform to the chosen wire protocol."""


class MessageFramer:
    def __init__(self, max_payload: int):
        self.max_payload = max_payload
        self.buffer = bytearray()

    def feed(self, chunk: bytes):
        self.buffer.extend(chunk)
        offset = 0
        try:
            while len(self.buffer) - offset >= LENGTH.size:
                size, = LENGTH.unpack_from(self.buffer, offset)
                if not 0 < size <= self.max_payload:
                    raise ProtocolError(f"Invalid payload length {size} (limit {self.max_payload})")
                end = offset + LENGTH.size + size
                if len(self.buffer) < end:
                    break
                payload = bytes(self.buffer[offset + LENGTH.size:end])
                offset = end
                yield payload
        finally:
            del self.buffer[:offset]


@dataclass(frozen=True)
class SpikeFormat:
    protocol: Protocol
    channel_ids: tuple[int, ...]
    window_ms: float
    total_channels: int
    channel_group: int = 0
    schema_version: int = 1
    wire_channel_ids: tuple[int, ...] = ()
    profile_id: str = ""
    profile_sha256: str = ""
    mapping_generation: int = 0


@dataclass(frozen=True)
class DecodedSpikes:
    format: SpikeFormat
    counts: NDArray[np.uint32]
    device_timestamp: int
    diagnostics: dict[str, int | str]


@dataclass(frozen=True)
class LslField:
    name: str
    unit: str
    type: str


class ProtocolStrategy(ABC):
    name: Protocol
    label: str
    pipe_markers: tuple[str, ...] = ()
    read_only = False
    max_payload: int | None = None
    discard_partial_frame = False
    lsl_fields: tuple[LslField, ...] = ()

    @abstractmethod
    def message_class(self) -> type[Message]:
        ...

    def decode(self, payload: bytes, cli_bin_ms: float) -> DecodedSpikes | None:
        try:
            message = self.message_class().FromString(payload)
        except DecodeError as exc:
            raise ProtocolError(f"Invalid {self.name} protobuf message") from exc
        return self.decode_message(message, cli_bin_ms)

    @abstractmethod
    def decode_message(self, message: Message, cli_bin_ms: float) -> DecodedSpikes | None:
        ...

    @abstractmethod
    def describe_lsl(self, format: SpikeFormat) -> dict[str, int | str]:
        ...

    def lsl_values(self, device_timestamp: int) -> tuple[float, ...]:
        return ()


class NeuralinsightCliStrategy(ProtocolStrategy):
    name: Protocol = "cli"
    label = "NeuralinsightCLI"
    pipe_markers = ("AIT.NeuralinsightCLI.", "AIT.ImplantDecoderKit.")
    read_only = True
    max_payload = CLI_MAX_BYTES
    discard_partial_frame = True
    lsl_fields = (LslField("device_timestamp_100us", "100us", "device_timestamp"),)

    @lru_cache(maxsize=1)
    def message_class(self) -> type[Message]:
        pool = descriptor_pool.DescriptorPool()
        pool.AddSerializedFile(files(__package__).joinpath("schemas/implant_decoder.pb").read_bytes())
        return message_factory.GetMessageClass(pool.FindMessageTypeByName("data_message.ImplantDecoderFrame"))

    def decode_message(self, frame: Message, cli_bin_ms: float) -> DecodedSpikes:
        if frame.schema_version not in (1, 2) or frame.mode != frame.SPIKES:
            raise ProtocolError("Expected ImplantDecoderFrame v1/v2 in SPIKES mode")
        first = 0 if frame.schema_version == 2 else 1
        wire_ids = tuple(frame.channels)
        if (not 1 <= len(wire_ids) <= 512 or len(set(wire_ids)) != len(wire_ids)
                or any(not first <= channel < first + 1024 for channel in wire_ids)):
            raise ProtocolError("Invalid CLI spike channel mapping")
        if (frame.sample_format != frame.UINT8 or frame.samples_per_channel != 1
                or len(frame.samples) != len(wire_ids)):
            raise ProtocolError("Expected one UINT8 sample per CLI spike channel")
        channel_ids = tuple(channel + 1 - first for channel in wire_ids)
        stream_format = SpikeFormat(
            self.name, channel_ids, cli_bin_ms, 1024, schema_version=frame.schema_version,
            wire_channel_ids=wire_ids, profile_id=frame.profile_id,
            profile_sha256=frame.profile_sha256, mapping_generation=frame.channel_mapping_generation,
        )
        counts = np.frombuffer(frame.samples, dtype=np.uint8).astype(np.uint32).reshape(1, -1)
        counts.setflags(write=False)
        return DecodedSpikes(stream_format, counts, frame.device_timestamp_100us,
                             {key: getattr(frame, key) for key in CLI_DIAGNOSTICS})

    def describe_lsl(self, format: SpikeFormat) -> dict[str, int | str]:
        return {
            "source_name": "NeuralinsightCLI.Spikes",
            "protocol": f"ImplantDecoderFrame_v{format.schema_version}",
            "window_ms_basis": "configured_not_in_frame",
            "device_timestamp_basis": "100us_may_wrap",
            "channel_mapping": "explicit_one_based",
            "wire_channel_index_base": 0 if format.schema_version == 2 else 1,
        }

    def lsl_values(self, device_timestamp: int) -> tuple[float, ...]:
        if not 0 <= device_timestamp <= 2**53:
            raise ValueError("Device timestamp cannot be represented exactly in LSL metadata")
        return (float(device_timestamp),)


class MotorBciStrategy(ProtocolStrategy):
    name: Protocol = "motorbci"
    label = "motorbci"

    @lru_cache(maxsize=1)
    def message_class(self) -> type[Message]:
        pool = descriptor_pool.DescriptorPool()
        schema = descriptor_pb2.FileDescriptorSet.FromString(
            files(__package__).joinpath("schemas/motor_schema_v1.pb").read_bytes()
        )
        for descriptor in schema.file:
            pool.Add(descriptor)
        return message_factory.GetMessageClass(pool.FindMessageTypeByName("data_message.DataMessage"))

    def decode_message(self, message: Message, cli_bin_ms: float) -> DecodedSpikes | None:
        if message.type != 4 or message.implant.type != 3:
            return None
        spikes = message.implant.spikes
        channels = spikes.num_channels
        if not 0 < channels <= spikes.num_channels_total <= 65536:
            raise ProtocolError("Invalid motorbci channel counts")
        if not 0 < spikes.bin_size <= 60000:
            raise ProtocolError("Invalid motorbci bin size")
        if not spikes.spike_data or len(spikes.spike_data) % channels:
            raise ProtocolError("Motorbci spike count shape does not match its channels")
        stream_format = SpikeFormat(
            self.name, tuple(range(1, channels + 1)), spikes.bin_size,
            spikes.num_channels_total, spikes.channel_group,
        )
        counts = np.asarray(spikes.spike_data, dtype=np.uint32).reshape(-1, channels)
        counts.setflags(write=False)
        return DecodedSpikes(stream_format, counts, spikes.timestamp_fpga,
                             {"message_timestamp": message.timestamp})

    def describe_lsl(self, format: SpikeFormat) -> dict[str, int | str]:
        return {
            "source_name": "motorbci.implant.spikes",
            "protocol": "motorbci_DataMessage_v1",
            "window_ms_basis": "upstream",
            "device_timestamp_basis": "upstream_unspecified",
            "channel_mapping": "wire_order_unverified",
            "wire_channel_index_base": "",
        }


STRATEGIES: dict[Protocol, ProtocolStrategy] = {
    strategy.name: strategy for strategy in (NeuralinsightCliStrategy(), MotorBciStrategy())
}


def select_protocol(pipe_name: str) -> Protocol:
    for strategy in STRATEGIES.values():
        if any(marker in pipe_name for marker in strategy.pipe_markers):
            return strategy.name
    return "motorbci"


def message_class(protocol: Protocol) -> type[Message]:
    return STRATEGIES[protocol].message_class()


def decode(payload: bytes, protocol: Protocol, cli_bin_ms: float) -> DecodedSpikes | None:
    return STRATEGIES[protocol].decode(payload, cli_bin_ms)
