"""
Configurações e constantes do D-PPG Vasoquant 1000 Reader.

Este módulo centraliza todas as constantes de configuração,
parâmetros de calibração e mapeamentos do protocolo.
"""

# =============================================================================
# CONFIGURAÇÕES DE CONEXÃO
# =============================================================================

DEFAULT_HOST = "192.168.0.234"
DEFAULT_PORT = 1100

# =============================================================================
# AVISO DE USO EM PESQUISA
# O software não está regularizado na ANVISA como dispositivo médico (RDC 657/2022).
# O aviso aparece na tela do app e em todo laudo PDF para que nenhum resultado
# circule sem essa ressalva.
# =============================================================================

RESEARCH_NOTICE_SHORT = "USO EXCLUSIVO EM PESQUISA"
RESEARCH_NOTICE = (
    "Software de pesquisa, não regularizado na ANVISA como dispositivo médico "
    "(RDC 657/2022). Não se destina a diagnóstico nem a decisão clínica."
)
AFFILIATION_NOTICE = (
    "Projeto independente, sem vínculo com a ELCAT GmbH. Vasoquant, vasoview e "
    "VASOSCREEN são nomes de produtos da ELCAT GmbH."
)

# =============================================================================
# CONSTANTES DO PROTOCOLO SERIAL
# =============================================================================

class Protocol:
    """Constantes do protocolo de comunicação com o Vasoquant."""
    ESC = 0x1B  # Escape - início de comando/label
    SOH = 0x01  # Start of Header
    EOT = 0x04  # End of Transmission
    ACK = 0x06  # Acknowledge
    DLE = 0x10  # Data Link Escape - polling de status
    GS = 0x1D   # Group Separator - header com tamanho


# =============================================================================
# PARÂMETROS DE AMOSTRAGEM E CALIBRAÇÃO
# =============================================================================

# Taxa de amostragem dos dados exportados (Hz)
# Conferida nos próprios exames:
# - Exercício: 8 movimentos em 16 segundos
# - Amostras no período de exercício: ~64
# - 64 amostras / 16 segundos = 4 Hz
ESTIMATED_SAMPLING_RATE = 4.0

# Fator de conversão ADC para %PPG
# ~27 unidades ADC correspondem a 1% de variação PPG
ADC_TO_PPG_FACTOR = 27.0


# =============================================================================
# MAPEAMENTO DE LABELS
# =============================================================================

# Códigos com que o programa guarda cada curva do exame. O aparelho não informa
# o membro: o byte do cabeçalho do bloco é o byte baixo do número da medida, e
# a tela de captura associa as curvas pela ordem das medidas.
LABEL_DESCRIPTIONS = {
    0xE2: "MID c/ Tq",   # Membro Inferior Direito, com Tourniquet
    0xE1: "MID s/ Tq",   # Membro Inferior Direito, sem Tourniquet
    0xE0: "MIE c/ Tq",   # Membro Inferior Esquerdo, com Tourniquet
    0xDF: "MIE s/ Tq",   # Membro Inferior Esquerdo, sem Tourniquet
}

# Mapeamento de label_byte para colunas na tabela de parâmetros
LABEL_TO_COLUMN = {
    0xDF: "mie",      # MIE sem Torniquete
    0xE1: "mid",      # MID sem Torniquete
    0xE0: "mie_tq",   # MIE com Torniquete
    0xE2: "mid_tq",   # MID com Torniquete
}


# =============================================================================
# PARÂMETROS DO ALGORITMO DE CÁLCULO
# =============================================================================

class AnalysisParams:
    """Parâmetros para o algoritmo de cálculo dos parâmetros PPG."""

    # Janela de suavização (média móvel) para achar o pico sem metadados
    SMOOTHING_WINDOW = 5

    # Limiar mínimo de amplitude (Vo, em %) para análise válida
    MIN_AMPLITUDE = 0.5

    # =========================================================================
    # THRESHOLDS PARA CÁLCULO DE PARÂMETROS
    # Definições do software original, implementadas de forma independente
    # =========================================================================

    # To: 97% de recuperação. Só usado quando o exame veio sem metadados;
    # com metadados vale o endpoint informado pelo aparelho.
    THRESHOLD_TO = 0.03

    # Th: 50% de recuperação
    THRESHOLD_TH = 0.50

    # =========================================================================
    # PARÂMETROS DO Ti (Extrapolação Linear Adaptativa)
    # Ti NÃO usa threshold crossing. Usa extrapolação linear do slope
    # inicial de recuperação.
    # =========================================================================

    # Limiar de queda em 3 segundos para escolher janela (em unidades ADC)
    # Se queda >= 10 ADC em 3s: usa janela de 3s (decaimento rápido)
    # Se queda < 10 ADC em 3s: usa janela de 6s (decaimento lento)
    TI_DELTA_THRESHOLD = 10

    # Janelas de tempo para extrapolação (em segundos)
    TI_FAST_WINDOW = 3   # Para sinais com decaimento rápido
    TI_SLOW_WINDOW = 6   # Para sinais com decaimento lento

    # Valor máximo de Ti (em segundos)
    TI_MAX_SECONDS = 120

    # =========================================================================
    # PARÂMETROS DE EXTRAPOLAÇÃO
    # Quando o sinal não cruza o threshold, usa extrapolação linear
    # =========================================================================

    # Tempo máximo de extrapolação em segundos (maior valor visto nos laudos)
    MAX_EXTRAPOLATION_TIME = 120.0

    # Número de amostras para calcular o slope de extrapolação
    # Usa os últimos N pontos para estimar a taxa de recuperação
    EXTRAPOLATION_FIT_SAMPLES = 10
