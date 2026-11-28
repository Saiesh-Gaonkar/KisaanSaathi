import React, { useRef, useState } from 'react';
import {
  Camera,
  CheckCircle2,
  Droplets,
  Edit3,
  FlaskConical,
  MapPin,
  Plus,
  Trash2,
  X,
} from 'lucide-react';
import { CROP_CATALOG, CROP_LIST, KARNATAKA_LOCATION_PRESETS } from '../data/cropCatalog';
import {
  confirmPendingAction,
  uploadShcPhoto,
} from '../services/advisorApi';
import type { PendingAction } from '../services/advisorApi';
import {
  deleteUserPlot,
  recordPlotIrrigation,
  saveServerValidatedPlot,
  toDateMs,
} from '../services/firebase';
import { LocationPicker } from './shared/LocationPicker';
import type {
  CropId,
  FarmPlot,
  IrrigationType,
  PlotAreaUnit,
  PreferredLanguage,
  SoilLabel,
  UnifiedLocation,
} from '../types';

export interface PlotManagerPanelProps {
  uid: string;
  plots: FarmPlot[];
  loading: boolean;
  defaultLocation: UnifiedLocation;
  preferredLanguage?: PreferredLanguage;
  isDemo?: boolean;
  demoOwnerUid?: string | null;
  onPlotsChanged?: () => void;
}

const SOIL_LABEL_OPTIONS: ReadonlyArray<{
  value: SoilLabel;
  label: string;
  hint: string;
}> = [
  { value: 'black_soil', label: 'Black Soil', hint: 'Heavy / moisture-retentive cotton soil' },
  { value: 'red_soil', label: 'Red Soil', hint: 'Warm upland well-drained soil' },
  { value: 'alluvial', label: 'Alluvial Soil', hint: 'Fertile river plains loam' },
  { value: 'sandy', label: 'Sandy Soil', hint: 'Fast-draining light soil' },
  { value: 'district_default', label: 'Use District Default', hint: 'Auto-lookup district SHC baseline' },
];

const QUICK_DISTRICT_LOCATIONS: ReadonlyArray<{
  key: string;
  label: string;
  loc: UnifiedLocation;
}> = [
  {
    key: 'KA_DWD',
    label: 'Hubballi / Dharwad (KA)',
    loc: KARNATAKA_LOCATION_PRESETS.hubballi,
  },
  {
    key: 'KA_BLG',
    label: 'Belagavi (KA)',
    loc: KARNATAKA_LOCATION_PRESETS.belagavi,
  },
  {
    key: 'PB_LDH',
    label: 'Ludhiana (PB)',
    loc: {
      state_code: 'PB',
      state: 'Punjab',
      district_code: 'PB_LDH',
      district: 'Ludhiana',
      taluk: 'Ludhiana East',
      village: 'Sahnewal',
      pincode: '141120',
      nearest_mandi_id: 'apmc_ludhiana_gill',
      formatted_address: 'Sahnewal Block, Ludhiana, Punjab 141120',
      lat: 30.901,
      lng: 75.8573,
      geohash: 'ttnf4',
      source: 'geocode',
    },
  },
  {
    key: 'HR_KNL',
    label: 'Karnal (HR)',
    loc: {
      state_code: 'HR',
      state: 'Haryana',
      district_code: 'HR_KNL',
      district: 'Karnal',
      taluk: 'Karnal',
      village: 'Nissing',
      pincode: '132024',
      nearest_mandi_id: 'apmc_karnal',
      formatted_address: 'Nissing Road, Karnal, Haryana 132024',
      lat: 29.6857,
      lng: 76.9905,
      geohash: 'ttn91',
      source: 'geocode',
    },
  },
  {
    key: 'MH_NSK',
    label: 'Nashik (MH)',
    loc: {
      state_code: 'MH',
      state: 'Maharashtra',
      district_code: 'MH_NSK',
      district: 'Nashik',
      taluk: 'Niphad',
      village: 'Lasalgaon',
      pincode: '422306',
      nearest_mandi_id: 'apmc_lasalgaon',
      formatted_address: 'Lasalgaon Mandi Road, Nashik, Maharashtra 422306',
      lat: 19.9975,
      lng: 73.7898,
      geohash: 'te7ud',
      source: 'geocode',
    },
  },
];

export function formatIstTimestamp(value: unknown): string {
  if (!value) return 'Not logged yet';
  const ms =
    typeof value === 'string'
      ? Date.parse(value)
      : toDateMs(value);
  if (!ms || Number.isNaN(ms)) return 'Not logged yet';
  return (
    new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
    }).format(new Date(ms)) + ' IST'
  );
}

function soilLabelFromPlot(p: FarmPlot): SoilLabel {
  if (p.soil_label) return p.soil_label;
  if (p.soil_type === 'black_cotton') return 'black_soil';
  if (p.soil_type === 'alluvial') return 'alluvial';
  if (p.soil_type === 'red_loamy') return 'red_soil';
  return 'district_default';
}

function soilWordsLabel(p: FarmPlot): string {
  const lbl = soilLabelFromPlot(p);
  const match = SOIL_LABEL_OPTIONS.find((o) => o.value === lbl);
  return match ? match.label : 'District Default';
}

export const PlotManagerPanel: React.FC<PlotManagerPanelProps> = ({
  uid,
  plots,
  loading,
  defaultLocation,
  preferredLanguage = 'en',
  isDemo = false,
  demoOwnerUid = null,
  onPlotsChanged,
}) => {
  const [modalOpen, setModalOpen] = useState(false);
  const [editingPlotId, setEditingPlotId] = useState<string | null>(null);
  const [plotName, setPlotName] = useState('Hubballi Tomato Plot');
  const [cropId, setCropId] = useState<CropId>('tomato');
  const [soilLabel, setSoilLabel] = useState<SoilLabel>('black_soil');
  const [areaValue, setAreaValue] = useState<number>(2.5);
  const [inputUnit, setInputUnit] = useState<PlotAreaUnit>('acre');
  const [irrigationType, setIrrigationType] = useState<IrrigationType>('drip');
  const [pumpDischargeLph, setPumpDischargeLph] = useState<string>('');
  const [establishmentMethod, setEstablishmentMethod] = useState<'transplanted' | 'dsr'>(
    'transplanted'
  );
  const [sowingDate, setSowingDate] = useState<string>(() =>
    new Date(Date.now() - 45 * 86400 * 1000).toISOString().split('T')[0]
  );
  const [location, setLocation] = useState<UnifiedLocation>(defaultLocation);

  const [saving, setSaving] = useState(false);
  const [irrBusyPlotId, setIrrBusyPlotId] = useState<string | null>(null);
  const [irrFeedback, setIrrFeedback] = useState<Record<string, string>>({});
  const [panelError, setPanelError] = useState<string | null>(null);

  // SHC Scan state
  const shcFileRef = useRef<HTMLInputElement | null>(null);
  const [shcTargetPlotId, setShcTargetPlotId] = useState<string | null>(null);
  const [shcBusy, setShcBusy] = useState(false);
  const [shcSessionId, setShcSessionId] = useState<string | null>(null);
  const [shcPending, setShcPending] = useState<PendingAction | null>(null);
  const [shcConfirmBusy, setShcConfirmBusy] = useState(false);

  const openCreateModal = () => {
    setEditingPlotId(null);
    setPlotName('New Irrigated Plot');
    setCropId('tomato');
    setSoilLabel('district_default');
    setAreaValue(2.5);
    setInputUnit('acre');
    setIrrigationType('drip');
    setPumpDischargeLph('');
    setEstablishmentMethod('transplanted');
    setSowingDate(new Date().toISOString().split('T')[0]);
    setLocation(defaultLocation);
    setPanelError(null);
    setModalOpen(true);
  };

  const openEditModal = (plot: FarmPlot) => {
    setEditingPlotId(plot.plot_id);
    setPlotName(plot.plot_name);
    setCropId(plot.current_crop_id);
    setSoilLabel(soilLabelFromPlot(plot));
    setAreaValue(plot.area_value ?? plot.area_acres);
    setInputUnit(plot.input_unit || 'acre');
    setIrrigationType(plot.irrigation_type);
    setPumpDischargeLph(plot.pump_discharge_lph ? String(plot.pump_discharge_lph) : '');
    setEstablishmentMethod(plot.establishment_method || 'transplanted');
    setSowingDate(plot.sowing_date);
    setLocation(plot.location);
    setPanelError(null);
    setModalOpen(true);
  };

  const handleSubmitPlot = async (e: React.FormEvent) => {
    e.preventDefault();
    setPanelError(null);
    setSaving(true);
    try {
      await saveServerValidatedPlot(
        uid,
        {
          plot_name: plotName.trim(),
          crop_id: cropId,
          sowing_date: sowingDate,
          soil_label: soilLabel,
          area_value: Number(areaValue),
          input_unit: inputUnit,
          irrigation_type: irrigationType,
          pump_discharge_lph: pumpDischargeLph ? Number(pumpDischargeLph) : null,
          establishment_method: cropId === 'paddy' ? establishmentMethod : null,
          location,
        },
        editingPlotId ?? undefined,
        isDemo,
        demoOwnerUid
      );
      setModalOpen(false);
      onPlotsChanged?.();
    } catch (err: any) {
      setPanelError(err?.detail || err?.message || 'Could not save plot.');
    } finally {
      setSaving(false);
    }
  };

  const handleLogIrrigation = async (plot: FarmPlot) => {
    setIrrBusyPlotId(plot.plot_id);
    setPanelError(null);
    try {
      const res = await recordPlotIrrigation(uid, plot.plot_id);
      setIrrFeedback((prev) => ({
        ...prev,
        [plot.plot_id]: `Logged: ${res.irrigated_at_ist}`,
      }));
      onPlotsChanged?.();
    } catch (err: any) {
      setPanelError(err?.detail || err?.message || 'Could not log irrigation event.');
    } finally {
      setIrrBusyPlotId(null);
    }
  };

  const handleTriggerShcScan = (plotId: string | null) => {
    setShcTargetPlotId(plotId);
    shcFileRef.current?.click();
  };

  const handleShcFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setShcBusy(true);
    setPanelError(null);
    try {
      const resp = await uploadShcPhoto({
        imageFile: file,
        plotId: shcTargetPlotId,
        language: preferredLanguage,
        uid,
      });
      setShcSessionId(resp.session_id);
      setShcPending(resp.pending_action ?? null);
    } catch (err: any) {
      setPanelError(
        err?.detail ||
          err?.message ||
          'Soil Health Card scan requires live backend engine connectivity.'
      );
    } finally {
      setShcBusy(false);
    }
  };

  const handleConfirmShc = async () => {
    if (!shcPending || !shcSessionId || shcConfirmBusy) return;
    setShcConfirmBusy(true);
    setPanelError(null);
    try {
      await confirmPendingAction({
        sessionId: shcSessionId,
        actionId: shcPending.action_id,
        payloadHash: shcPending.payload_hash,
        uid,
      });
      setShcPending(null);
      setShcSessionId(null);
      onPlotsChanged?.();
    } catch (err: any) {
      setPanelError(err?.detail || err?.message || 'Could not save SHC profile.');
    } finally {
      setShcConfirmBusy(false);
    }
  };

  const handleDistrictPreset = (dc: string) => {
    const found = QUICK_DISTRICT_LOCATIONS.find((q) => q.key === dc);
    if (found) {
      setLocation(found.loc);
    }
  };

  const primarySoilPlot = plots.find((p) => p.soil_profile) || null;

  return (
    <div className="space-y-4">
      <input
        ref={shcFileRef}
        type="file"
        accept="image/*"
        className="hidden"
        data-testid="shc-file-input"
        onChange={handleShcFileChange}
      />

      {/* Soil Health Summary & SHC Scan Header */}
      <div className="rounded-2xl border border-emerald-200 bg-emerald-50/60 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-start space-x-3">
          <div className="w-9 h-9 rounded-xl bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0">
            <FlaskConical className="w-5 h-5" />
          </div>
          <div className="text-xs space-y-0.5">
            <div className="font-bold text-slate-900">Soil Health Profile (SHC)</div>
            {primarySoilPlot?.soil_profile ? (
              <div className="text-slate-700">
                N: <strong>{primarySoilPlot.soil_profile.n}</strong> • P:{' '}
                <strong>{primarySoilPlot.soil_profile.p}</strong> • K:{' '}
                <strong>{primarySoilPlot.soil_profile.k}</strong> kg/ha • pH{' '}
                <strong>{primarySoilPlot.soil_profile.ph}</strong> ({soilWordsLabel(primarySoilPlot)})
              </div>
            ) : (
              <div className="text-slate-600">
                Using regional SHC baseline until you scan your Soil Health Card photo.
              </div>
            )}
          </div>
        </div>

        <div className="grid grid-cols-2 sm:flex items-center gap-2 w-full sm:w-auto">
          <button
            type="button"
            disabled={shcBusy}
            onClick={() => handleTriggerShcScan(plots[0]?.plot_id ?? null)}
            data-testid="scan-shc-btn"
            className="px-3 py-2.5 sm:py-2 rounded-xl border border-emerald-300 bg-white hover:bg-emerald-50 text-emerald-800 text-xs font-bold flex items-center justify-center space-x-1.5 disabled:opacity-60"
          >
            <Camera className="w-3.5 h-3.5 shrink-0" />
            <span className="truncate">{shcBusy ? 'Scanning...' : 'Scan SHC'}</span>
          </button>
          <button
            type="button"
            onClick={openCreateModal}
            data-testid="add-plot-btn"
            className="px-3 py-2.5 sm:py-2 bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl text-xs font-bold flex items-center justify-center space-x-1"
          >
            <Plus className="w-3.5 h-3.5 shrink-0" />
            <span>Add Plot</span>
          </button>
        </div>
      </div>

      {panelError && (
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
        >
          {panelError}
        </div>
      )}

      {/* Pending SHC Confirmation Banner */}
      {shcPending && (
        <div
          data-testid="shc-confirm-card"
          className="rounded-2xl border border-amber-200 bg-amber-50 p-4 space-y-2.5 text-xs"
        >
          <div className="font-bold text-amber-950">{shcPending.summary}</div>
          <div className="text-amber-900">
            Review extracted nutrients above before saving permanently onto your plot profile.
          </div>
          <div className="flex items-center space-x-2">
            <button
              type="button"
              disabled={shcConfirmBusy}
              onClick={handleConfirmShc}
              className="px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold disabled:opacity-60"
            >
              {shcConfirmBusy ? 'Saving...' : 'Confirm & Save SHC'}
            </button>
            <button
              type="button"
              onClick={() => setShcPending(null)}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 font-semibold"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Plot Cards Grid */}
      {loading ? (
        <p className="text-xs text-slate-400">Loading farm plots...</p>
      ) : plots.length === 0 ? (
        <p className="text-xs text-slate-500 py-8 text-center border border-dashed border-slate-200 rounded-2xl">
          No farm plots registered yet. Click &ldquo;Add Plot&rdquo; or seed Demo Data.
        </p>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {plots.map((p) => (
            <div
              key={p.plot_id}
              data-testid={`plot-card-${p.plot_id}`}
              className="p-4 rounded-2xl border border-slate-200 bg-white shadow-xs space-y-3 text-xs"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-bold text-slate-900 text-sm">{p.plot_name}</div>
                  <div className="text-[11px] text-emerald-700 font-semibold mt-0.5">
                    {CROP_CATALOG[p.current_crop_id]?.display_name || p.current_crop_id} •{' '}
                    {p.area_value ?? p.area_acres} {p.input_unit} ({p.area_acres} acres)
                  </div>
                </div>
                <div className="flex items-center space-x-1">
                  <button
                    type="button"
                    onClick={() => openEditModal(p)}
                    className="p-1.5 rounded-lg text-slate-500 hover:text-emerald-700 hover:bg-slate-100"
                    title="Edit plot"
                  >
                    <Edit3 className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await deleteUserPlot(uid, p.plot_id);
                      onPlotsChanged?.();
                    }}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-red-600 hover:bg-rose-50"
                    title="Delete plot"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2 text-[11px] text-slate-600 bg-slate-50 p-2.5 rounded-xl">
                <div>
                  <span className="text-slate-400">Soil:</span>{' '}
                  <strong className="text-slate-800">{soilWordsLabel(p)}</strong>
                </div>
                <div>
                  <span className="text-slate-400">Irrigation:</span>{' '}
                  <strong className="uppercase text-slate-800">{p.irrigation_type}</strong>
                </div>
                <div>
                  <span className="text-slate-400">Sowing:</span>{' '}
                  <strong className="text-slate-800">{p.sowing_date}</strong>
                </div>
                <div className="truncate flex items-center space-x-1">
                  <MapPin className="w-3 h-3 text-slate-400 shrink-0" />
                  <span className="truncate">
                    {p.location.village}, {p.location.state_code}
                  </span>
                </div>
              </div>

              <div className="pt-2 flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-t border-slate-100">
                <div className="text-[11px] text-slate-600">
                  <span className="text-slate-400">Last Watered: </span>
                  <span className="font-semibold text-slate-800">
                    {formatIstTimestamp(p.last_irrigated_at)}
                  </span>
                </div>

                <button
                  type="button"
                  data-testid={`log-irrigation-btn-${p.plot_id}`}
                  disabled={irrBusyPlotId === p.plot_id}
                  onClick={() => handleLogIrrigation(p)}
                  className="w-full sm:w-auto px-3 py-2 sm:py-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-[11px] font-bold flex items-center justify-center space-x-1 shrink-0 disabled:opacity-60"
                >
                  <Droplets className="w-3 h-3" />
                  <span>{irrBusyPlotId === p.plot_id ? 'Logging...' : 'Log Irrigation'}</span>
                </button>
              </div>

              {irrFeedback[p.plot_id] && (
                <div className="flex items-center space-x-1 text-[11px] text-emerald-700 font-semibold">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  <span>{irrFeedback[p.plot_id]}</span>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Add / Edit Plot Modal (Bottom-sheet on mobile, centered on desktop) */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-end sm:items-center justify-center p-0 sm:p-4"
          role="dialog"
          aria-label={editingPlotId ? 'Edit Farm Field Plot' : 'Add Farm Field Plot'}
        >
          <div className="bg-white rounded-t-3xl sm:rounded-3xl max-w-lg w-full p-5 sm:p-6 pb-safe space-y-4 shadow-2xl border border-slate-200 max-h-[92dvh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h3 className="text-lg font-bold text-slate-900">
                {editingPlotId ? 'Edit Farm Field Plot' : 'Add Farm Field Plot'}
              </h3>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="text-slate-400 hover:text-slate-600 p-1"
                aria-label="Close plot modal"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleSubmitPlot} className="space-y-3">
              <div className="space-y-1">
                <label className="text-xs font-bold text-slate-700">Field / Plot Name</label>
                <input
                  type="text"
                  value={plotName}
                  onChange={(e) => setPlotName(e.target.value)}
                  required
                  className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Crop (13 Crops)</label>
                  <select
                    value={cropId}
                    onChange={(e) => setCropId(e.target.value as CropId)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    {CROP_LIST.map((c) => (
                      <option key={c.crop_id} value={c.crop_id}>
                        {c.display_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Soil Type</label>
                  <select
                    value={soilLabel}
                    onChange={(e) => setSoilLabel(e.target.value as SoilLabel)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    {SOIL_LABEL_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {cropId === 'paddy' && (
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">
                    Paddy Establishment Method
                  </label>
                  <select
                    value={establishmentMethod}
                    onChange={(e) =>
                      setEstablishmentMethod(e.target.value as 'transplanted' | 'dsr')
                    }
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    <option value="transplanted">Transplanted (Nursery)</option>
                    <option value="dsr">Direct Seeded Rice (DSR)</option>
                  </select>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Field Size</label>
                  <input
                    type="number"
                    min="0.1"
                    step="0.1"
                    value={areaValue}
                    onChange={(e) => setAreaValue(Number(e.target.value))}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Local Unit</label>
                  <select
                    value={inputUnit}
                    onChange={(e) => setInputUnit(e.target.value as PlotAreaUnit)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    <option value="acre">Acres</option>
                    <option value="guntha">Guntha</option>
                    <option value="killa">Killa</option>
                    <option value="bigha">Bigha</option>
                    <option value="hectare">Hectares</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Sowing Date</label>
                  <input
                    type="date"
                    value={sowingDate}
                    onChange={(e) => setSowingDate(e.target.value)}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Irrigation Type</label>
                  <select
                    value={irrigationType}
                    onChange={(e) => setIrrigationType(e.target.value as IrrigationType)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    <option value="drip">Drip</option>
                    <option value="sprinkler">Sprinkler</option>
                    <option value="flood">Flood</option>
                    <option value="rainfed">Rainfed</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">
                    Pump Capacity (L/hr, optional)
                  </label>
                  <input
                    type="number"
                    min="100"
                    step="100"
                    placeholder="e.g. 10000"
                    value={pumpDischargeLph}
                    onChange={(e) => setPumpDischargeLph(e.target.value)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                  />
                </div>
              </div>

              <div className="space-y-1">
                <label className="text-xs font-bold text-slate-700">Quick Region Preset</label>
                <div className="flex flex-wrap gap-1.5">
                  {QUICK_DISTRICT_LOCATIONS.map((q) => (
                    <button
                      key={q.key}
                      type="button"
                      onClick={() => handleDistrictPreset(q.key)}
                      className={`px-2 py-1 rounded-lg border text-[11px] font-semibold ${
                        location.district_code === q.loc.district_code
                          ? 'bg-emerald-600 text-white border-emerald-600'
                          : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                      }`}
                    >
                      {q.label}
                    </button>
                  ))}
                </div>
              </div>

              <LocationPicker
                value={location}
                onChange={setLocation}
                label="Field Location (GPS / Map)"
                compact
              />

              <div className="pt-3 flex justify-end space-x-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="px-4 py-2 text-xs font-semibold text-slate-600"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-5 py-2 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold rounded-xl disabled:opacity-60"
                >
                  {saving ? 'Saving...' : editingPlotId ? 'Update Plot' : 'Save Plot'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
