# -*- coding: utf-8 -*-
"""
Input validation layer for analysis requests.
"""

import os
import glob
import re
from datetime import datetime
from typing import Optional

from .models import AnalysisRequest, ValidationResult, ProductType, ProcessingMode, PeriodType
from ..config.constants import SEASONS


def _validate_netcdf_source(path: str, label: str, res: ValidationResult) -> None:
    """Valida una ruta de entrada NetCDF (directorio con archivos diarios o archivo .nc consolidado)."""
    if not path:
        res.add_error(f"Debe especificar el directorio o archivo NetCDF {label}.")
    elif os.path.isfile(path):
        if not path.lower().endswith(".nc"):
            res.add_error(f"El archivo {label} debe tener extensión .nc: '{path}'")
    elif os.path.isdir(path):
        nc_files = glob.glob(os.path.join(path, "*.nc"))
        if not nc_files:
            res.add_warning(f"No se encontraron archivos .nc en el directorio {label}: '{path}'")
    else:
        res.add_error(f"La ruta {label} no existe o no es un directorio/archivo .nc válido: '{path}'")


def validate_analysis_request(req: AnalysisRequest) -> ValidationResult:
    """
    Valida exhaustivamente una solicitud de análisis antes de su ejecución.
    """
    res = ValidationResult(is_valid=True)

    # 1. Validación de CSV de estaciones
    if not req.csv_path:
        res.add_error("Debe especificar la ruta al archivo CSV de estaciones en formato CDT.")
    elif not os.path.exists(req.csv_path):
        res.add_error(f"El archivo CSV de estaciones no existe: '{req.csv_path}'")
    else:
        try:
            with open(req.csv_path, "r", encoding="utf-8") as f:
                header_lines = [f.readline().strip() for _ in range(5)]
            if len(header_lines) < 5 or any(not line for line in header_lines[:4]):
                res.add_error(
                    "El archivo CSV no cumple con el formato CDT requerido (mínimo 4 filas de metadatos + datos)."
                )
        except Exception as e:
            res.add_error(f"Error al leer el archivo CSV de estaciones: {str(e)}")

    # 2. Validación de fuente NetCDF original (carpeta diaria o archivo único consolidado)
    _validate_netcdf_source(req.dir_original, "original", res)

    # 3. Validación de fuente NetCDF corregida (carpeta diaria o archivo único consolidado)
    _validate_netcdf_source(req.dir_merged, "corregido", res)

    # 4. Validación de DEM (Obligatorio para CHIRTS)
    if req.product == ProductType.CHIRTS:
        if not req.dem_path:
            res.add_error("Debe especificar la ruta al archivo DEM en NetCDF para el relieve sombreado de temperatura.")
        elif not os.path.exists(req.dem_path):
            res.add_error(f"El archivo DEM no existe: '{req.dem_path}'")

    # 5. Validación según el modo de procesamiento
    if req.mode == ProcessingMode.DAILY:
        if not req.date_str:
            res.add_error("El parámetro 'date_str' (YYYY-MM-DD) es obligatorio en modo diario (DAILY).")
        else:
            try:
                datetime.strptime(req.date_str, "%Y-%m-%d")
            except ValueError:
                res.add_error(f"Formato de fecha inválido para modo diario: '{req.date_str}'. Use 'YYYY-MM-DD'.")

    elif req.mode in [ProcessingMode.ANNUAL, ProcessingMode.PERIOD]:
        if req.yini is None or req.yend is None:
            res.add_error("Debe especificar los años inicial y final ('yini' y 'yend').")
        elif req.yini > req.yend:
            res.add_error(f"El año inicial ({req.yini}) no puede ser mayor que el año final ({req.yend}).")

        if req.mode == ProcessingMode.PERIOD:
            if req.period_type is None:
                res.add_error("En modo 'period' debe especificar 'period_type' ('season' o 'months').")
            elif req.period_type == PeriodType.SEASON:
                if not req.all_seasons and (not req.season or req.season not in SEASONS):
                    res.add_error(
                        f"Temporada inválida o no seleccionada: '{req.season}'. Opciones: {list(SEASONS.keys())} o active 'all_seasons'."
                    )
            elif req.period_type == PeriodType.MONTHS:
                if not req.months:
                    res.add_error("Debe especificar al menos un mes (1–12) en modo period_type='months'.")
                else:
                    invalid_months = [m for m in req.months if not (1 <= m <= 12)]
                    if invalid_months:
                        res.add_error(f"Meses inválidos encontrados: {invalid_months}. Deben estar en el rango 1 a 12.")

    # 6. Validación de extent geográfico si fue suministrado
    if req.extent is not None:
        if len(req.extent) != 4:
            res.add_error("La extensión espacial (extent) debe ser una tupla de 4 valores (xmin, xmax, ymin, ymax).")
        else:
            xmin, xmax, ymin, ymax = req.extent
            if xmin >= xmax:
                res.add_error(f"Longitud mínima ({xmin}) debe ser menor que longitud máxima ({xmax}).")
            if ymin >= ymax:
                res.add_error(f"Latitud mínima ({ymin}) debe ser menor que latitud máxima ({ymax}).")

    return res
