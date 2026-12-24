"""Presupuesto de memoria disponible para la selección de modelos."""

def memory_for_models(hw=None) -> tuple[float, str]:
    """GB utilizables por los modelos: la VRAM con GPU dedicada; con memoria
    unificada (Apple Silicon) o sin GPU, el 75 % de la RAM."""
    import sys
    import psutil
    ram = psutil.virtual_memory().total / (1024 ** 3)
    # El hardware ya detectado al arrancar (volver a detectarlo relanza nvidia-smi).
    vram = float(getattr(hw, "total_vram_gb", 0) or 0)
    if sys.platform == "darwin" or vram < 4:
        return round(ram * 0.75, 1), "ram"
    return round(vram, 1), "vram"
