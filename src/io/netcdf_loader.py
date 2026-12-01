# -*- coding: utf-8 -*-
"""
NetCDF loading and coordinate normalization utilities.
"""

import os
import glob
from typing import Dict, List, Optional, Tuple
import pandas as pd
import xarray as xr

from ..config.constants import FILL_VALUE

# Caché por proceso para NetCDFs consolidados: {abs_path: (mtime, da_cube, date_to_idx)}
_CUBE_CACHE: Dict[str, Tuple[float, xr.DataArray, Dict[str, int]]] = {}


def rename_coords_latlon(da: xr.DataArray) -> xr.DataArray:
    """
    Normaliza los nombres de coordenadas espaciales de un DataArray a 'lon' y 'lat'.

    Detecta variaciones comunes como 'longitude', 'long', 'x' y 'latitude', 'y'.

    Parámetros
    ----------
    da : xarray.DataArray
        DataArray de entrada.

    Retorna
    -------
    xarray.DataArray
        DataArray con dimensiones/coordenadas normalizadas a 'lon' y 'lat'.
    """
    coord_map = {}
    for cn in list(da.coords):
        low = cn.lower()
        if low in ["longitude", "long", "lon", "x"]:
            coord_map[cn] = "lon"
        elif low in ["latitude", "lat", "y"]:
            coord_map[cn] = "lat"
    if coord_map:
        da = da.rename(coord_map)
    return da


def _select_primary_data_var(ds: xr.Dataset) -> xr.DataArray:
    """Selecciona la variable principal (3D con dimensión temporal si existe) de un Dataset."""
    for vname in ds.data_vars:
        da = ds[vname]
        if da.ndim >= 3:
            return da
    return list(ds.data_vars.values())[0]


def _normalize_time_dim(da: xr.DataArray) -> xr.DataArray:
    """Normaliza el nombre de la dimensión temporal a 'time' cuando usa alias comunes."""
    if "time" in da.dims:
        return da
    for cand in da.dims:
        if str(cand).lower() in ["t", "date", "time_counter", "fecha"]:
            return da.rename({cand: "time"})
    return da


def _get_cached_cube(nc_path: str) -> Tuple[xr.DataArray, Dict[str, int]]:
    """
    Abre un archivo NetCDF consolidado en modo lazy y construye un índice rápido YYYYMMDD -> idx.
    Se invalida automáticamente si cambia el mtime del archivo.
    """
    abs_path = os.path.abspath(nc_path)
    mtime = os.path.getmtime(abs_path)
    cached = _CUBE_CACHE.get(abs_path)
    if cached is not None and cached[0] == mtime:
        return cached[1], cached[2]

    ds = xr.open_dataset(abs_path)
    da = _select_primary_data_var(ds)
    da = rename_coords_latlon(da)
    da = _normalize_time_dim(da)

    date_to_idx: Dict[str, int] = {}
    if "time" in da.coords:
        for i, tval in enumerate(da["time"].values):
            if hasattr(tval, "strftime"):
                ymd = tval.strftime("%Y%m%d")
            else:
                ymd = pd.Timestamp(tval).strftime("%Y%m%d")
            if ymd not in date_to_idx:
                date_to_idx[ymd] = i

    _CUBE_CACHE[abs_path] = (mtime, da, date_to_idx)
    return da, date_to_idx


def resolve_consolidated_nc(path: str) -> Optional[str]:
    """
    Determina si `path` apunta a un archivo NetCDF consolidado (o a una carpeta con un único .nc multitemporal).
    Retorna la ruta absoluta del archivo si es consolidado, o None si corresponde a archivos diarios.
    """
    if not path:
        return None
    if os.path.isfile(path) and path.lower().endswith(".nc"):
        return os.path.abspath(path)
    if os.path.isdir(path):
        nc_files = sorted(glob.glob(os.path.join(path, "*.nc")))
        if len(nc_files) == 1:
            candidate = os.path.abspath(nc_files[0])
            try:
                da, _ = _get_cached_cube(candidate)
                if "time" in da.dims and da.sizes.get("time", 0) > 1:
                    return candidate
            except Exception:
                return None
    return None


def load_daily_from_cube(nc_path: str, date_str: str) -> xr.DataArray:
    """Extrae un campo 2D (lat, lon) para `date_str` desde un NetCDF consolidado 3D."""
    da_cube, date_to_idx = _get_cached_cube(nc_path)
    ymd = str(date_str).replace("-", "")
    if ymd not in date_to_idx:
        raise FileNotFoundError(
            f"No se encontró la fecha {date_str} en el archivo NetCDF consolidado '{nc_path}'."
        )
    idx = date_to_idx[ymd]
    da_day = da_cube.isel(time=idx, drop=True)
    return da_day.where(da_day != FILL_VALUE)


def load_cube_for_dates(nc_path: str, dates_ymd: List[str]) -> xr.DataArray:
    """Extrae un sub-cubo 3D (time, lat, lon) para una lista de fechas YYYYMMDD."""
    da_cube, date_to_idx = _get_cached_cube(nc_path)
    clean_dates = [str(d).replace("-", "") for d in dates_ymd]
    indices = [date_to_idx[ymd] for ymd in clean_dates if ymd in date_to_idx]
    if not indices:
        raise FileNotFoundError(
            f"No se encontraron datos en '{nc_path}' para las fechas solicitadas."
        )
    da_sub = da_cube.isel(time=indices)
    return da_sub.where(da_sub != FILL_VALUE)


def load_cube_for_year(nc_path: str, year: int) -> xr.DataArray:
    """Extrae un sub-cubo 3D (time, lat, lon) con todos los días de un año dado."""
    da_cube, date_to_idx = _get_cached_cube(nc_path)
    prefix = f"{int(year):04d}"
    indices = [idx for ymd, idx in date_to_idx.items() if ymd.startswith(prefix)]
    if not indices:
        raise FileNotFoundError(
            f"No se encontraron datos para el año {year} en el archivo NetCDF consolidado '{nc_path}'."
        )
    da_yr = da_cube.isel(time=indices)
    return da_yr.where(da_yr != FILL_VALUE)


def load_daily_chirts_raw(
    dir_chirts: str, date_str: str, prefix: str = "temp_"
) -> xr.DataArray:
    """
    Carga un archivo diario de producto grillado original (CHIRTS/CHIRPS) en NetCDF.

    Busca un archivo con patrón <prefix>YYYYMMDD.nc dentro de `dir_chirts`
    o utiliza coincidencia inteligente por fecha si el prefijo difiere.

    Parámetros
    ----------
    dir_chirts : str
        Directorio donde residen los NetCDFs originales.
    date_str : str
        Fecha en formato 'YYYY-MM-DD' o 'YYYYMMDD'.
    prefix : str, opcional
        Prefijo del nombre de archivo (por defecto 'temp_').

    Retorna
    -------
    xarray.DataArray
        Campo grillado diario con coordenadas normalizadas.
    """
    cube_path = resolve_consolidated_nc(dir_chirts)
    if cube_path is not None:
        return load_daily_from_cube(cube_path, date_str)

    ymd = str(date_str).replace("-", "")
    fname = f"{prefix}{ymd}.nc"
    path = os.path.join(dir_chirts, fname)

    if not os.path.exists(path):
        # 1. Intentar búsqueda con glob usando el prefijo dado
        matches = glob.glob(os.path.join(dir_chirts, f"{prefix}{ymd}*.nc"))
        if not matches:
            # 2. Búsqueda inteligente: buscar cualquier archivo que contenga la fecha ymd
            matches = glob.glob(os.path.join(dir_chirts, f"*{ymd}*.nc"))
        if matches:
            path = matches[0]
        else:
            raise FileNotFoundError(f"No se encontró archivo diario original para fecha {date_str} en '{dir_chirts}' (patrones probados: '{fname}', '*{ymd}*.nc')")

    ds = xr.open_dataset(path)
    da = list(ds.data_vars.values())[0]
    da = rename_coords_latlon(da)
    da = da.where(da != FILL_VALUE)

    if "time" in da.coords and getattr(da["time"], "size", 0) == 1:
        da = da.squeeze("time", drop=True)

    return da


def load_daily_chirts_corr(
    dir_merged: str, date_str: str, prefix: Optional[str] = None
) -> xr.DataArray:
    """
    Carga un archivo diario de producto grillado corregido en formato NetCDF.

    Busca automáticamente un archivo con patrón '*_mrg_YYYYMMDD.nc' o `<prefix>_mrg_YYYYMMDD.nc`.

    Parámetros
    ----------
    dir_merged : str
        Directorio con los NetCDFs corregidos.
    date_str : str
        Fecha en formato 'YYYY-MM-DD' o 'YYYYMMDD'.
    prefix : str, opcional
        Prefijo opcional para limitar la búsqueda (ej. 'tmax', 'precip').

    Retorna
    -------
    xarray.DataArray
        Campo grillado diario corregido con coordenadas normalizadas.
    """
    cube_path = resolve_consolidated_nc(dir_merged)
    if cube_path is not None:
        return load_daily_from_cube(cube_path, date_str)

    ymd = str(date_str).replace("-", "")
    if prefix:
        pattern = os.path.join(dir_merged, f"{prefix}_mrg_{ymd}*.nc")
    else:
        pattern = os.path.join(dir_merged, f"*_mrg_{ymd}*.nc")

    files = sorted(glob.glob(pattern))

    if not files:
        # Fallback de búsqueda para archivos corregidos que contengan mrg y fecha
        files = sorted(glob.glob(os.path.join(dir_merged, f"*mrg*{ymd}*.nc")))
        if not files:
            files = sorted(glob.glob(os.path.join(dir_merged, f"*{ymd}*.nc")))

    if len(files) == 0:
        raise FileNotFoundError(f"No se encontró archivo corregido con patrón: {pattern} en {dir_merged}")
    if len(files) > 1 and prefix:
        exact = [f for f in files if f"{prefix}_mrg_{ymd}" in os.path.basename(f)]
        if len(exact) == 1:
            files = exact

    path = files[0]
    ds = xr.open_dataset(path)
    da = list(ds.data_vars.values())[0]
    da = rename_coords_latlon(da)
    da = da.where(da != FILL_VALUE)

    if "time" in da.coords and getattr(da["time"], "size", 0) == 1:
        da = da.squeeze("time", drop=True)

    return da


def load_dem_dataset(dem_path: str) -> xr.DataArray:
    """
    Carga un modelo digital de elevación (DEM) en NetCDF y normaliza sus coordenadas.

    Parámetros
    ----------
    dem_path : str
        Ruta al archivo NetCDF del DEM.

    Retorna
    -------
    xarray.DataArray
        DataArray 2D de elevación con coordenadas 'lon' y 'lat'.
    """
    if not os.path.exists(dem_path):
        raise FileNotFoundError(f"No existe el archivo DEM especificado: {dem_path}")

    ds = xr.open_dataset(dem_path)
    da = list(ds.data_vars.values())[0]
    da = rename_coords_latlon(da)

    if "time" in da.coords and getattr(da["time"], "size", 0) == 1:
        da = da.squeeze("time", drop=True)

    return da


def detect_product_label(source_path: str, var: str = "precip") -> str:
    """
    Detecta la etiqueta del producto climático a partir del nombre del archivo o carpeta original.

    Ejemplos:
    - 'chirpsv2_...' / 'chirps-v2...' -> 'CHIRPSv2'
    - 'chirpsv3_...' / 'chirps-v3...' -> 'CHIRPSv3'
    - 'CHIRTS-ERA5.daily_Tmax...' -> 'CHIRTS'
    """
    is_precip = str(var).lower() in ["precip", "pr", "rain", "lluvia"]
    candidates = []
    if source_path:
        candidates.append(os.path.basename(os.path.normpath(source_path)).lower())
        if os.path.isdir(source_path):
            nc_files = sorted(glob.glob(os.path.join(source_path, "*.nc")))
            if nc_files:
                candidates.append(os.path.basename(nc_files[0]).lower())

    joined = " ".join(candidates)
    if is_precip:
        if any(tok in joined for tok in ["chirpsv3", "chirps-v3", "chirps_v3"]):
            return "CHIRPSv3"
        if any(tok in joined for tok in ["chirpsv2", "chirps-v2", "chirps_v2"]):
            return "CHIRPSv2"
        return "CHIRPS"
    return "CHIRTS"


def find_matching_netcdf_files(
    directory: str, pattern_prefix: str, year: Optional[int] = None
) -> List[str]:
    """
    Busca archivos NetCDF que coincidan con un prefijo y opcionalmente un año.
    """
    if year is not None:
        glob_pat = os.path.join(directory, f"{pattern_prefix}{year}*.nc")
    else:
        glob_pat = os.path.join(directory, f"{pattern_prefix}*.nc")
    return sorted(glob.glob(glob_pat))
