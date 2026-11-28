import React, { useState } from 'react';
import { MapPin, Navigation } from 'lucide-react';
import {
  buildDistrictCode,
  encodeGeohash,
  KARNATAKA_LOCATION_PRESETS,
  SUPPORTED_STATES,
} from '../../data/cropCatalog';
import type { UnifiedLocation } from '../../types';

interface LocationPickerProps {
  value: UnifiedLocation;
  onChange: (loc: UnifiedLocation) => void;
  label?: string;
  compact?: boolean;
}

export const LocationPicker: React.FC<LocationPickerProps> = ({
  value,
  onChange,
  label = 'Location (State, District, Village & GPS)',
  compact = false,
}) => {
  const [detecting, setDetecting] = useState(false);
  const [geoError, setGeoError] = useState('');

  const updateLoc = (patch: Partial<UnifiedLocation>, sourceOverride?: UnifiedLocation['source']) => {
    const nextStateCode = patch.state_code ?? value.state_code ?? 'KA';
    const nextDistrict = patch.district ?? value.district ?? 'Dharwad';
    const nextLat = patch.lat ?? value.lat;
    const nextLng = patch.lng ?? value.lng;
    const nextStateName =
      patch.state ??
      SUPPORTED_STATES.find((s) => s.code === nextStateCode)?.name ??
      value.state ??
      'Karnataka';

    onChange({
      ...value,
      ...patch,
      state_code: nextStateCode,
      state: nextStateName,
      district_code: patch.district_code ?? buildDistrictCode(nextStateCode, nextDistrict),
      geohash: encodeGeohash(nextLat, nextLng, 5),
      source: sourceOverride ?? patch.source ?? 'manual',
    });
  };

  const handleDetectGPS = () => {
    if (!('geolocation' in navigator)) {
      setGeoError('Browser geolocation is unavailable; select a preset or type coordinates.');
      return;
    }
    setDetecting(true);
    setGeoError('');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = Number(pos.coords.latitude.toFixed(6));
        const lng = Number(pos.coords.longitude.toFixed(6));
        if (lat < 6.5 || lat > 37.5 || lng < 68.0 || lng > 97.5) {
          setGeoError('Detected coordinates fall outside India bounding box; keeping selected preset.');
        } else {
          updateLoc({ lat, lng }, 'gps');
        }
        setDetecting(false);
      },
      () => {
        setDetecting(false);
        setGeoError('Could not retrieve browser GPS; using selected/manual coordinates.');
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  };

  const coordsInvalid = value.lat < 6.5 || value.lat > 37.5 || value.lng < 68.0 || value.lng > 97.5;
  const pincodeInvalid = Boolean(value.pincode && !/^[1-9][0-9]{5}$/.test(value.pincode));

  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <label className="text-xs font-bold text-slate-700">{label}</label>
        <button
          type="button"
          onClick={handleDetectGPS}
          disabled={detecting}
          className="text-[11px] font-semibold text-emerald-700 hover:text-emerald-800 flex items-center space-x-1 shrink-0"
        >
          <Navigation className={`w-3 h-3 ${detecting ? 'animate-spin' : ''}`} />
          <span>{detecting ? 'Detecting GPS...' : 'Auto-Detect GPS'}</span>
        </button>
      </div>

      {/* Presets */}
      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <span className="text-[10px] font-bold text-slate-400 uppercase mr-1">District Presets:</span>
        {Object.entries(KARNATAKA_LOCATION_PRESETS).map(([key, preset]) => (
          <button
            key={key}
            type="button"
            onClick={() => onChange({ ...preset })}
            className={`px-2 py-0.5 rounded-md font-medium border transition-colors ${
              value.village === preset.village && value.district === preset.district
                ? 'bg-emerald-50 border-emerald-300 text-emerald-800'
                : 'bg-slate-50 border-slate-200 hover:bg-slate-100 text-slate-700'
            }`}
          >
            {preset.village}
          </button>
        ))}
      </div>

      {/* State, District, Village */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
        <div>
          <label className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">State</label>
          <select
            value={value.state_code || 'KA'}
            onChange={(e) => {
              const code = e.target.value;
              const matched = SUPPORTED_STATES.find((s) => s.code === code);
              updateLoc({ state_code: code, state: matched?.name || 'Karnataka' });
            }}
            className="w-full px-2.5 py-2 rounded-xl border border-slate-300 text-xs bg-white focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
          >
            {SUPPORTED_STATES.map((s) => (
              <option key={s.code} value={s.code}>
                {s.name} ({s.code})
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">District</label>
          <input
            type="text"
            value={value.district}
            onChange={(e) => updateLoc({ district: e.target.value })}
            required
            placeholder="Dharwad"
            className="w-full px-2.5 py-2 rounded-xl border border-slate-300 text-xs focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
          />
        </div>
        <div>
          <label className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">Village / Town</label>
          <input
            type="text"
            value={value.village}
            onChange={(e) => updateLoc({ village: e.target.value })}
            required
            placeholder="Hubballi"
            className="w-full px-2.5 py-2 rounded-xl border border-slate-300 text-xs focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
          />
        </div>
      </div>

      {!compact && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <div className="sm:col-span-2 relative">
            <MapPin className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
            <input
              type="text"
              value={value.formatted_address}
              onChange={(e) => updateLoc({ formatted_address: e.target.value })}
              placeholder="Full formatted address or Mandi Gate"
              required
              className="w-full pl-9 pr-3 py-2 rounded-xl border border-slate-300 text-xs focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
            />
          </div>
          <div>
            <input
              type="text"
              maxLength={6}
              value={value.pincode || ''}
              onChange={(e) => updateLoc({ pincode: e.target.value.trim() || null })}
              placeholder="PIN (e.g. 580025)"
              className="w-full px-2.5 py-2 rounded-xl border border-slate-300 text-xs font-mono focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
            />
          </div>
        </div>
      )}

      {/* GPS Lat & Lng */}
      <div className="grid grid-cols-2 gap-2">
        <div>
          <label className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">Latitude (°N)</label>
          <input
            type="number"
            step="0.000001"
            min="6.5"
            max="37.5"
            value={value.lat}
            onChange={(e) => updateLoc({ lat: parseFloat(e.target.value) || 0 })}
            required
            className="w-full px-2.5 py-1.5 rounded-xl border border-slate-300 text-xs font-mono focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
          />
        </div>
        <div>
          <label className="text-[10px] uppercase font-bold text-slate-400 block mb-0.5">Longitude (°E)</label>
          <input
            type="number"
            step="0.000001"
            min="68.0"
            max="97.5"
            value={value.lng}
            onChange={(e) => updateLoc({ lng: parseFloat(e.target.value) || 0 })}
            required
            className="w-full px-2.5 py-1.5 rounded-xl border border-slate-300 text-xs font-mono focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600 outline-none"
          />
        </div>
      </div>

      {coordsInvalid && (
        <p className="text-[11px] text-red-600 font-medium">
          Coordinates must be inside India bounding box (lat 6.5–37.5, lng 68.0–97.5).
        </p>
      )}
      {pincodeInvalid && (
        <p className="text-[11px] text-red-600 font-medium">
          Pincode must be a valid 6-digit Indian PIN starting with 1–9.
        </p>
      )}
      {geoError && <p className="text-[11px] text-amber-700">{geoError}</p>}
    </div>
  );
};
