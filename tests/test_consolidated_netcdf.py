# -*- coding: utf-8 -*-
"""
Unit tests for consolidated multi-time (3D) NetCDF cube loading and aggregations.
"""

import numpy as np
import pandas as pd
import xarray as xr

from src.config.constants import FILL_VALUE
from src.io.netcdf_loader import (
    load_daily_chirts_raw,
    load_daily_chirts_corr,
    resolve_consolidated_nc,
)
from src.core.spatial import load_annual_temp_stat, load_daily_sum_for_year
from src.core.climatology import (
    get_dates_for_period,
    load_period_stat_raw,
    load_period_stat_corr,
)
from src.application.models import AnalysisRequest, ProductType, ProcessingMode
from src.application.validators import validate_analysis_request


def _make_3d_cube(
    path: str,
    dates: pd.DatetimeIndex,
    var_name: str = "precip",
    coord_names: tuple = ("latitude", "longitude"),
    base_val: float = 10.0,
) -> str:
    """Crea un NetCDF 3D sintético (time, lat, lon) con _FillValue = -9999."""
    lat_name, lon_name = coord_names
    lats = np.array([13.5, 14.0], dtype=np.float32)
    lons = np.array([-89.5, -89.0], dtype=np.float32)

    data = np.full((len(dates), len(lats), len(lons)), base_val, dtype=np.float32)
    # Variar valores por día para verificar selección exacta y estadísticas
    for i in range(len(dates)):
        data[i, :, :] = base_val + float(i % 5)
    # Insertar un FILL_VALUE en el primer punto del primer día
    data[0, 0, 0] = np.float32(FILL_VALUE)

    ds = xr.Dataset(
        {
            var_name: (
                ["time", lat_name, lon_name],
                data,
                {"_FillValue": np.float32(FILL_VALUE), "missing_value": np.float32(FILL_VALUE)},
            )
        },
        coords={
            "time": dates,
            lat_name: lats,
            lon_name: lons,
        },
    )
    ds.to_netcdf(path)
    ds.close()
    return path


def test_consolidated_daily_slice_and_folder_autodetect(tmp_path):
    """Verifica extracción diaria desde archivo .nc único y autodetección en carpeta."""
    dates = pd.date_range("2005-01-01", "2005-01-10", freq="D")
    nc_raw = _make_3d_cube(
        str(tmp_path / "chirpsv2_1991_2020.nc"),
        dates,
        var_name="precip",
        coord_names=("latitude", "longitude"),
        base_val=5.0,
    )
    mrg_dir = tmp_path / "merged_folder"
    mrg_dir.mkdir()
    _make_3d_cube(
        str(mrg_dir / "chirpsv3_merged.nc"),
        dates,
        var_name="precip",
        coord_names=("lat", "lon"),
        base_val=8.0,
    )

    assert resolve_consolidated_nc(nc_raw) == nc_raw
    assert resolve_consolidated_nc(str(mrg_dir)) is not None

    # Día 0 (2005-01-01) tiene FILL_VALUE en (0, 0) y 5.0 en el resto
    da_raw_d0 = load_daily_chirts_raw(nc_raw, "2005-01-01")
    assert set(da_raw_d0.dims) == {"lat", "lon"}
    assert np.isnan(da_raw_d0.values[0, 0])
    assert float(da_raw_d0.values[1, 1]) == 5.0

    # Día 2 (2005-01-03) tiene 5.0 + 2 = 7.0 para raw y 8.0 + 2 = 10.0 para corr
    da_raw_d2 = load_daily_chirts_raw(nc_raw, "20050103")
    da_corr_d2 = load_daily_chirts_corr(str(mrg_dir), "2005-01-03")
    assert float(da_raw_d2.values[0, 0]) == 7.0
    assert float(da_corr_d2.values[0, 0]) == 10.0


def test_consolidated_annual_aggregations(tmp_path):
    """Verifica agregaciones anuales de temperatura y precipitación sobre cubos 3D."""
    dates = pd.date_range("2004-12-30", "2005-01-05", freq="D")
    nc_temp = _make_3d_cube(
        str(tmp_path / "chirts_tmax.nc"),
        dates,
        var_name="temp",
        coord_names=("latitude", "longitude"),
        base_val=25.0,
    )

    # En 2005 hay 5 días (indices 2..6 -> valores 27, 28, 29, 25, 26)
    da_mean = load_annual_temp_stat(nc_temp, 2005, "temp_", "tmax", "mean")
    da_max = load_annual_temp_stat(nc_temp, 2005, "temp_", "tmax", "max")
    da_min = load_annual_temp_stat(nc_temp, 2005, "temp_", "tmax", "min")

    np.testing.assert_allclose(da_mean.values, 27.0)
    np.testing.assert_allclose(da_max.values, 29.0)
    np.testing.assert_allclose(da_min.values, 25.0)

    # Precipitación acumulada anual en 2005 (27+28+29+25+26 = 135.0)
    da_sum = load_daily_sum_for_year(nc_temp, 2005, "precip_")
    np.testing.assert_allclose(da_sum.values, 135.0)


def test_consolidated_period_djfm_cross_year(tmp_path):
    """Verifica extracción de temporada DJFM cruzando de año desde cubo 3D."""
    dates = pd.date_range("2004-12-01", "2005-03-31", freq="D")
    nc_raw = _make_3d_cube(
        str(tmp_path / "raw_djfm.nc"),
        dates,
        var_name="temp",
        base_val=20.0,
    )
    nc_corr = _make_3d_cube(
        str(tmp_path / "corr_djfm.nc"),
        dates,
        var_name="temp",
        base_val=21.0,
    )

    djfm_dates = get_dates_for_period(2005, "season", season="DJFM")
    da_raw_p = load_period_stat_raw(nc_raw, djfm_dates, "temp_", "mean")
    da_corr_p = load_period_stat_corr(nc_corr, djfm_dates, "tmax", "max")

    assert da_raw_p.shape == (2, 2)
    assert float(da_corr_p.values[0, 0]) == 25.0  # max(21 + 0..4)


def test_validator_accepts_consolidated_nc_files(tmp_path):
    """Verifica que validate_analysis_request acepte archivos .nc únicos."""
    csv_path = tmp_path / "stations.csv"
    csv_path.write_text(
        "ID,ST1\nLON,-89.0\nLAT,13.5\nELV,500\n20050101,10.0\n",
        encoding="utf-8",
    )
    dates = pd.date_range("2005-01-01", "2005-01-03", freq="D")
    nc_raw = _make_3d_cube(str(tmp_path / "raw.nc"), dates)
    nc_corr = _make_3d_cube(str(tmp_path / "corr.nc"), dates)

    req = AnalysisRequest(
        product=ProductType.CHIRPS,
        csv_path=str(csv_path),
        dir_original=nc_raw,
        dir_merged=nc_corr,
        out_dir=str(tmp_path / "out"),
        mode=ProcessingMode.DAILY,
        date_str="2005-01-01",
    )
    val = validate_analysis_request(req)
    assert val.is_valid, f"Errores inesperados: {val.errors}"


def test_export_cmp_csv_empty_stations_writes_headers(tmp_path):
    """Verifica que export_cmp_csv y build_station_improvement_csv escriban encabezados aunque no haya estaciones."""
    from src.io.exporters import export_cmp_csv, build_station_improvement_csv

    empty_stations = pd.DataFrame(columns=["station_id", "lon", "lat", "elev", "obs"])
    da = xr.DataArray(
        np.ones((2, 2), dtype=np.float32),
        dims=["lat", "lon"],
        coords={"lat": [13.5, 14.0], "lon": [-89.5, -89.0]},
    )

    out_cmp = str(tmp_path / "empty_cmp.csv")
    export_cmp_csv(empty_stations, da, da, 1991, "precip", "accum", out_cmp)
    df_cmp = pd.read_csv(out_cmp)
    assert df_cmp.empty
    assert "grid_raw" in df_cmp.columns and "err_corr" in df_cmp.columns

    out_imp = str(tmp_path / "empty_imp.csv")
    build_station_improvement_csv([out_cmp], "precip", "accum", out_imp, metric="rmse")
    df_imp = pd.read_csv(out_imp)
    assert df_imp.empty
    assert "RMSE_raw" in df_imp.columns and "improvement_pct" in df_imp.columns


def test_detect_product_label_from_paths(tmp_path):
    """Verifica autodetección de CHIRPSv2, CHIRPSv3 y CHIRTS desde rutas o nombres de archivo."""
    from src.io.netcdf_loader import detect_product_label

    assert detect_product_label("chirpsv2_ca-rd_1991-2020_centroamerica.nc", "precip") == "CHIRPSv2"
    assert detect_product_label("chirpsv3_ca-rd_1991_2020_centroamerica.nc", "precip") == "CHIRPSv3"
    assert detect_product_label("datos_precip_genericos", "precip") == "CHIRPS"
    assert detect_product_label("CHIRTS-ERA5.daily_Tmax.1991-2020_centroamerica.nc", "tmax") == "CHIRTS"
    assert detect_product_label("CHIRTS-ERA5.daily_Tmin.1991-2020_centroamerica.nc", "tmin") == "CHIRTS"

    # También detecta dentro de carpetas con archivos diarios
    v3_dir = tmp_path / "precip_v3"
    v3_dir.mkdir()
    (v3_dir / "chirps-v3.0.1991.01.01.nc").write_text("", encoding="utf-8")
    assert detect_product_label(str(v3_dir), "precip") == "CHIRPSv3"


def test_plot_delta_grid_field_float32_vs_float64_coords(tmp_path):
    """Verifica que plot_delta_grid_field alinee coordenadas float64 (CHIRPSv3) vs float32 (CDT) sin error fmax."""
    from src.visualization.maps import plot_delta_grid_field

    lats_64 = np.array([13.5, 14.0], dtype=np.float64) + 1e-8
    lons_64 = np.array([-89.5, -89.0], dtype=np.float64) - 1e-8
    lats_32 = np.array([13.5, 14.0], dtype=np.float32)
    lons_32 = np.array([-89.5, -89.0], dtype=np.float32)

    da_raw = xr.DataArray(np.full((2, 2), 100.0, dtype=np.float32), dims=["lat", "lon"], coords={"lat": lats_64, "lon": lons_64})
    da_corr = xr.DataArray(np.full((2, 2), 110.0, dtype=np.float32), dims=["lat", "lon"], coords={"lat": lats_32, "lon": lons_32})
    dem = xr.DataArray(np.full((2, 2), 500.0, dtype=np.float32), dims=["lat", "lon"], coords={"lat": lats_32, "lon": lons_32})

    out_png = str(tmp_path / "delta_aligned.png")
    res = plot_delta_grid_field(da_raw, da_corr, dem, out_png, "Test Align", units="mm")
    assert (tmp_path / "delta_aligned.png").exists()
    assert res == out_png
