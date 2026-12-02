"""Parâmetros compartilhados entre simulador, features de referência e firmware.

Qualquer mudança aqui deve ser refletida em firmware/main/config.h.
Valores de projeto vêm do seminário (slides 15-19).
"""

# --- Janela de aquisição -------------------------------------------------
WINDOW_S = 2.0              # duração da aquisição por ciclo (s)

# --- Vibração: ADXL345 (SPI, ODR 3200 Hz, ±4 g, full resolution) ---------
FS_VIB = 3200               # Hz
VIB_LSB_G = 0.0039          # g/LSB (3,9 mg/LSB)
VIB_RANGE_G = 4.0           # fundo de escala (±g)
VIB_NOISE_G = (0.0116, 0.0116, 0.0172)  # ruído RMS por eixo (290/430 µg/√Hz × √1600 Hz)
# Eixos: x = radial horizontal, y = radial vertical (sente 1 g), z = axial
N_FFT_VIB = 2048            # Δf = 1,5625 Hz; Welch com 50% de sobreposição

# --- Corrente: SCT-013-005 (5 A / 1 V RMS) no ADC do ESP32 ---------------
# A versão de 5 A aproveita melhor o ADC para um motor de bancada (~3 A).
FS_CUR = 5000               # Hz
N_FFT_CUR = 8192            # Δf = 0,61 Hz
CUR_A_PER_V = 5.0
ADC_BITS = 12
ADC_VREF = 3.3
ADC_BIAS_V = 1.65
ADC_ENOB = 9.5              # bits efetivos (slide 21)

# --- Áudio: INMP441 (I2S) -------------------------------------------------
FS_AUD = 16000              # Hz
N_FFT_AUD = 1024            # Δf = 15,6 Hz; Welch
AUD_BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)   # centros de oitava

# --- Motor de referência (4 polos, 60 Hz) ---------------------------------
POLES = 4
F_LINE = 60.0
SLIP_MIN, SLIP_MAX = 0.01, 0.04   # escorregamento a vazio / plena carga
I_RATED_A = 3.0             # corrente nominal (motor de bancada ~0,75 kW)

# --- ISO 20816-3 (grupo 2, base rígida) — limites em mm/s RMS ------------
# Nota: motores < 15 kW estão fora do escopo formal da norma; usamos como referência.
ISO_ZONES_MM_S = (1.4, 2.8, 4.5)  # A/B, B/C, C/D

# --- Banda para velocidade RMS -------------------------------------------
VEL_BAND_HZ = (10.0, 1000.0)

# --- Detecção (Nível 1) ---------------------------------------------------
EMA_ALPHA = 0.5             # 0,3 até 22/11 (cauda de até 6 janelas após a falha)
Z_LIMIT = 3.0
PERSIST_N = 3
RELEASE_N = 2               # em alarme: n janelas cruas normais seguidas reiniciam a EMA (0 desliga)
BASELINE_CYCLES = 20        # ciclos para aprender o estado saudável
