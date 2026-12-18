"""The parser must give the same blocks however TCP slices the stream."""
import pytest

from src.protocol import parse_buffer
from conftest import raw_block, metadata, synthetic_samples

DLE = b'\x10'


def feed(chunks, final=False):
    buf, blocks = bytearray(), []
    for chunk in chunks:
        buf.extend(chunk)
        new, buf = parse_buffer(buf)
        blocks += new
    if final:
        new, buf = parse_buffer(buf, final=True)
        blocks += new
    return blocks


def test_whole_block():
    (block,) = feed([raw_block(), DLE])
    assert block.label_byte == 0xDF
    assert block.exam_number == 1234
    assert block.samples_raw == synthetic_samples()
    assert (block.hw_baseline, block.hw_To_samples, block.hw_Th_samples) == (2000, 100, 20)
    assert (block.hw_amplitude, block.hw_Fo_x100, block.hw_Ti) == (150, 4500, 12)
    assert block.hw_peak_index == 65 + 7
    assert block.hw_end_index == block.hw_peak_index + 100


def test_every_split_point_keeps_hardware_metadata():
    """Regression: a packet boundary inside the trailer used to drop it silently."""
    raw = raw_block()
    for cut in range(1, len(raw)):
        blocks = feed([raw[:cut], raw[cut:], DLE])
        assert len(blocks) == 1, cut
        assert blocks[0].hw_To_samples == 100, cut
        assert blocks[0].exam_number == 1234, cut


def test_byte_by_byte():
    raw = raw_block() + raw_block(label=0xE1, meta=metadata(exam=1235))
    blocks = feed([bytes([b]) for b in raw] + [DLE])
    assert [b.label_byte for b in blocks] == [0xDF, 0xE1]
    assert [b.exam_number for b in blocks] == [1234, 1235]
    assert all(b.hw_To_samples == 100 for b in blocks)


@pytest.mark.parametrize("field", ["to_samples", "th_samples", "ti", "peak_raw"])
def test_escape_value_inside_metadata(field):
    """0x1B is a legitimate value (27 samples, 27 s); it is not a new block."""
    raw = raw_block(meta=metadata(**{field: 0x1B}))
    for cut in range(len(raw) - 19, len(raw)):
        (block,) = feed([raw[:cut], raw[cut:], DLE])
        assert block.hw_To_samples is not None
        assert block.hw_flags == 0


def test_four_channels_with_polling_between():
    stream = b''.join(DLE * 3 + raw_block(label=lb, meta=metadata(exam=n))
                      for lb, n in [(0xE2, 10), (0xE1, 11), (0xE0, 12), (0xDF, 13)])
    blocks = feed([stream[i:i + 7] for i in range(0, len(stream), 7)] + [DLE])
    assert [b.label_byte for b in blocks] == [0xE2, 0xE1, 0xE0, 0xDF]
    assert [b.exam_number for b in blocks] == [10, 11, 12, 13]


def test_block_without_metadata():
    raw = raw_block(meta=b'') + raw_block(label=0xE1)
    first, second = feed([raw, DLE])
    assert first.hw_To_samples is None and first.exam_number is None
    assert second.hw_To_samples == 100


def test_metadata_without_final_eot_is_not_trusted():
    bad = bytearray(metadata())
    bad[-1] = 0x00
    (block,) = feed([raw_block(meta=bytes(bad)), DLE])
    assert block.hw_To_samples is None and block.hw_baseline is None


def test_disconnect_keeps_complete_samples_and_drops_partial_block():
    raw = raw_block()
    truncated_meta = raw[:-10]
    assert feed([truncated_meta]) == []
    (block,) = feed([truncated_meta], final=True)
    assert block.samples_raw == synthetic_samples()
    assert block.hw_To_samples is None
    assert feed([raw[:200]], final=True) == []


def test_corrupt_size_does_not_stall_the_stream():
    bogus = bytes([0x1B, 0x4C, 0xDF, 0x04, 0x01, 0x1D, 0x00, 0xFF, 0xFF])
    (block,) = feed([bogus + raw_block(), DLE])
    assert block.hw_To_samples == 100


def test_noise_is_discarded():
    blocks = feed([DLE * 50 + b'\x1b\x00garbage' + raw_block() + DLE])
    assert len(blocks) == 1


def test_trailer_that_looks_like_a_block_header():
    """Binary fields can spell out a whole header; that is still the trailer."""
    meta = metadata(to_samples=100, th_samples=27, amplitude=76, fo_x100=260, peak_raw=29)
    assert meta[10:16] == bytes([0x1B, 0x4C, 0x00, 0x04, 0x01, 0x1D])
    raw = raw_block(meta=meta)
    for cut in range(1, len(raw)):
        (block,) = feed([raw[:cut], raw[cut:], DLE])
        assert block.hw_To_samples == 100 and block.hw_amplitude == 76, cut
    (block,) = feed([bytes([b]) for b in raw] + [DLE])
    assert block.hw_To_samples == 100
