"""
Parser do protocolo de comunicação do Vasoquant 1000.

Este módulo implementa a decodificação do protocolo serial
usado pelo Vasoquant para enviar dados PPG.

Formato do protocolo:
    ESC (0x1B) + 'L' (0x4C) + label + EOT + SOH + GS + size + dados + metadados
"""

from typing import Optional, Tuple, List
from dataclasses import dataclass

from .config import Protocol, ESTIMATED_SAMPLING_RATE
from .models import PPGBlock


@dataclass
class ParseResult:
    """Resultado do parsing de um bloco."""
    block: Optional[PPGBlock]
    bytes_consumed: int
    needs_more_data: bool


# Tamanho fixo do bloco de metadados que o aparelho envia após as amostras:
# GS + baseline(2) + 3 bytes + GS + exame(2) + 10 bytes de parâmetros (o último é EOT).
METADATA_SIZE = 19

# Tamanho do cabeçalho: ESC 'L' label EOT SOH GS xx size_lo size_hi
HEADER_SIZE = 9

# Um exame tem ~200 a 500 amostras (4 Hz). Um tamanho absurdo indica cabeçalho
# corrompido; sem este teto o parser ficaria esperando para sempre por dados
# que nunca chegam e travaria a recepção dos blocos seguintes.
MAX_SAMPLES = 8192


def parse_buffer(buffer: bytearray, final: bool = False) -> Tuple[List[PPGBlock], bytearray]:
    """
    Parseia o buffer procurando blocos PPG completos.

    Args:
        buffer: Buffer com dados recebidos
        final: True quando não virão mais dados (desconexão). Nesse caso um
            bloco com amostras completas é aceito mesmo com metadados cortados,
            e o que sobrar incompleto é descartado.

    Returns:
        Tupla (lista de blocos encontrados, buffer restante)
    """
    blocks = []
    remaining = buffer

    while True:
        result = _try_parse_block(remaining, final)

        if result.needs_more_data:
            if final:
                remaining = bytearray()
            break

        if result.block:
            blocks.append(result.block)

        remaining = remaining[result.bytes_consumed:]

        if result.bytes_consumed == 0 or not remaining:
            break

    return blocks, remaining


def _try_parse_block(buffer: bytearray, final: bool = False) -> ParseResult:
    """
    Tenta parsear um bloco do início do buffer.

    Args:
        buffer: Buffer com dados
        final: True se não virão mais dados

    Returns:
        ParseResult com o bloco (se encontrado) e bytes consumidos
    """
    # Procurar início de bloco: ESC (0x1B)
    try:
        esc_pos = buffer.index(Protocol.ESC)
    except ValueError:
        return ParseResult(None, len(buffer), False)

    # Verificar bytes suficientes para header
    if esc_pos + HEADER_SIZE > len(buffer):
        return ParseResult(None, 0, True)

    # Verificar formato válido: ESC + 'L' + label + EOT + SOH + GS
    if not _is_valid_header(buffer, esc_pos):
        # Não é bloco válido, pular o ESC
        return ParseResult(None, esc_pos + 1, False)

    label_byte = buffer[esc_pos + 2]

    # Extrair tamanho (bytes 7 e 8, little-endian)
    num_samples = buffer[esc_pos + 7] | (buffer[esc_pos + 8] << 8)
    if num_samples == 0 or num_samples > MAX_SAMPLES:
        return ParseResult(None, esc_pos + 1, False)

    # Calcular posição dos dados
    data_start = esc_pos + HEADER_SIZE
    data_end = data_start + (num_samples * 2)

    # Verificar se temos todos os dados
    if data_end > len(buffer):
        return ParseResult(None, 0, True)

    # Metadados: esperar o bloco INTEIRO antes de decidir. Decidir com menos
    # bytes (ou ao ver um 0x1B qualquer, que pode ser só um valor dentro dos
    # metadados) descartava em silêncio os parâmetros do aparelho quando o
    # pacote TCP era cortado no meio, e a análise caía no modo somente software.
    metadata_len = _metadata_length(buffer, data_end, final)
    if metadata_len is None:
        return ParseResult(None, 0, True)

    samples = _extract_samples(buffer, data_start, data_end)
    metadata_raw = bytes(buffer[data_end:data_end + metadata_len])

    block = PPGBlock(label_byte, samples, None, metadata_raw)
    _apply_metadata(block, metadata_raw)

    return ParseResult(block, data_end + metadata_len, False)


def _metadata_length(buffer: bytearray, data_end: int, final: bool) -> Optional[int]:
    """
    Quantos bytes de metadados seguem as amostras.

    Returns:
        Número de bytes (0 = bloco sem metadados), ou None se ainda é preciso
        esperar mais dados para decidir.
    """
    available = len(buffer) - data_end

    if available == 0:
        return 0 if final else None

    # Metadados sempre começam com GS. Qualquer outra coisa (próximo bloco,
    # polling) significa que este bloco veio sem metadados.
    if buffer[data_end] != Protocol.GS:
        return 0

    # Caso normal: os 19 bytes chegaram e têm a forma esperada. Decide-se aqui,
    # antes de procurar ESC, porque 0x1B é um valor legítimo dentro deles
    # (27 amostras, 27 s) e não pode ser confundido com um bloco novo.
    if (available >= METADATA_SIZE and buffer[data_end + 6] == Protocol.GS
            and buffer[data_end + METADATA_SIZE - 1] == Protocol.EOT):
        return METADATA_SIZE

    # Com menos de 19 bytes ainda não dá para decidir nada: os campos são
    # binários e podem, por acaso, imitar um cabeçalho de bloco inteiro.
    if available < METADATA_SIZE and not final:
        return None

    # Os 19 bytes estão aqui (ou a conexão acabou) e não têm a forma esperada.
    # Um novo cabeçalho válido antes do fim esperado encerra os metadados ali.
    limit = min(available, METADATA_SIZE)
    for k in range(1, limit):
        pos = data_end + k
        if buffer[pos] != Protocol.ESC:
            continue
        if pos + 6 > len(buffer):
            if final:
                break
            return None  # ainda não dá para saber se é um cabeçalho
        if _is_valid_header(buffer, pos):
            return k

    if available >= METADATA_SIZE:
        return METADATA_SIZE
    return available if final else None


def _apply_metadata(block: PPGBlock, metadata: bytes) -> None:
    """Preenche número do exame e valores do hardware a partir dos metadados."""
    if len(metadata) < 3 or metadata[0] != Protocol.GS:
        return

    # Layout fixo, conferido em todos os blocos capturados.
    if (len(metadata) >= METADATA_SIZE and metadata[6] == Protocol.GS
            and metadata[METADATA_SIZE - 1] == Protocol.EOT):
        exam_number = metadata[7] | (metadata[8] << 8)
        block.exam_number = exam_number or None
        payload_start = 9
    else:
        exam_number, payload_start = _extract_exam_number(metadata)
        block.exam_number = exam_number

    if payload_start is None or payload_start + 10 > len(metadata):
        return
    if metadata[payload_start + 9] != Protocol.EOT:
        return  # sem o EOT final não se confia em nenhum campo

    block.hw_baseline = metadata[1] | (metadata[2] << 8)
    _extract_hw_metadata(block, metadata[payload_start:])


def _is_valid_header(buffer: bytearray, pos: int) -> bool:
    """Verifica se a posição contém um header de bloco válido."""
    return (
        buffer[pos + 1] == 0x4C and      # 'L'
        buffer[pos + 3] == Protocol.EOT and
        buffer[pos + 4] == Protocol.SOH and
        buffer[pos + 5] == Protocol.GS
    )


def _extract_samples(buffer: bytearray, start: int, end: int) -> List[int]:
    """Extrai amostras 16-bit little-endian do buffer."""
    samples = []
    for i in range(start, end, 2):
        if i + 1 < len(buffer):
            low = buffer[i]
            high = buffer[i + 1]
            value = low | (high << 8)
            samples.append(value)
    return samples


def _extract_exam_number(metadata: bytes) -> Tuple[Optional[int], Optional[int]]:
    """
    Extrai o número do exame dos metadados.

    Padrão observado: 00 00 00 GS LL HH [payload...]
    onde HHLL é o número do exame em little-endian.

    Returns:
        Tupla (exam_number, payload_start_index) ou (None, None)
    """
    for i in range(len(metadata) - 5):
        if (metadata[i] == 0x00 and
            metadata[i + 1] == 0x00 and
            metadata[i + 2] == 0x00 and
            metadata[i + 3] == Protocol.GS):

            exam_low = metadata[i + 4]
            exam_high = metadata[i + 5]
            exam_number = exam_low | (exam_high << 8)

            # Validar: números típicos são 1-9999
            if 1 <= exam_number <= 9999:
                return exam_number, i + 6

    return None, None


def _extract_hw_metadata(block: PPGBlock, payload: bytes) -> None:
    """
    Extrai parâmetros calculados pelo hardware do payload de metadados.

    Formato do payload (10 bytes, conferido em todos os blocos capturados):
        Byte 0:    To_samples (end_index - peak_index, em amostras)
        Byte 1:    Th_samples (amostras até 50% recuperação)
        Bytes 2-3: amplitude (16-bit LE, peak - baseline, ADC)
        Bytes 4-5: Fo × 100 (16-bit LE, em 0.01 %·s)
        Byte 6:    peak_raw (peak_index = peak_raw + 2×sr - 1)
        Byte 7:    Ti (segundos, inteiro)
        Byte 8:    flags (0x00=normal, 0x80=sem endpoint)
        Byte 9:    0x04 (EOT)

    Args:
        block: Bloco PPG para preencher
        payload: Bytes do payload (a partir de após exam_number)
    """
    sr = int(ESTIMATED_SAMPLING_RATE)

    # Validate before trusting: a genuine hardware block ends with EOT (0x04) at
    # byte 9. Without this guard a spurious exam-number match in trailing bytes
    # could populate garbage metadata and silently override the software analysis
    # (the hardware path is taken whenever these fields are set). Verified: all
    # real captured blocks have EOT here.
    if len(payload) < 10 or payload[9] != 0x04:
        return

    block.hw_To_samples = payload[0]
    block.hw_Th_samples = payload[1]
    block.hw_amplitude = payload[2] | (payload[3] << 8)
    block.hw_Fo_x100 = payload[4] | (payload[5] << 8)

    peak_raw = payload[6]
    block.hw_peak_index = peak_raw + 2 * sr - 1  # peak_raw + 7

    block.hw_Ti = payload[7]
    block.hw_flags = payload[8]

    # Calcular end_index
    block.hw_end_index = block.hw_peak_index + block.hw_To_samples
