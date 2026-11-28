import React, { useState, useEffect } from 'react';
import { useParams, Link } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import {
  useBatches,
  useBatchAdvisory,
  useBatchPrivateTerms,
  useBids,
  useMarketplaceUsers,
  useRoutes,
} from '../../hooks/useRealtime';
import { CROP_CATALOG } from '../../data/cropCatalog';
import {
  acceptDeal,
  publishBatchToMarketplace,
  updateBatchPrivateTerms,
  formatINR,
  isLiveFirebaseConfigured,
  auth,
} from '../../services/firebase';
import { computeTripsRequired } from '../../services/demoFallbackMath';
import { runSimulation, checkEngineHealth } from '../../services/aiSimulation';
import type { MandiFeeMode, PreferredLanguage } from '../../types';
import {
  ArrowLeft,
  Sparkles,
  Store,
  Truck,
  Star,
  CheckCircle2,
  AlertCircle,
  Send,
  ChevronRight,
  Info,
  MapPin,
  Zap,
  Loader2,
  Brain,
  ShieldCheck,
  TrendingUp,
  AlertTriangle,
  Snowflake,
  Scale,
  Lock,
  Pencil,
} from 'lucide-react';

const SIMULATION_STAGES = [
  { label: 'Acquiring Atomic Batch Lock on Firestore...', icon: Zap, duration: 2000 },
  {
    label: 'Agent 1: Market Intelligence Analyst scanning Agmarknet & Bids...',
    icon: TrendingUp,
    duration: 5000,
  },
  {
    label: 'Agent 2: Logistics & Risk Analyst evaluating split-loads & decay...',
    icon: Truck,
    duration: 5000,
  },
  {
    label: 'Agent 3: Lead Economic Strategist ranking all 3 channels...',
    icon: Brain,
    duration: 5000,
  },
  {
    label: 'Running Gate 7 Grounding & Karnataka Statutory Verification...',
    icon: ShieldCheck,
    duration: 2000,
  },
];

export const BatchDetailView: React.FC = () => {
  const { batchId } = useParams<{ batchId: string }>();
  const { profile, user } = useAuth();

  const { batches } = useBatches();
  const { bids } = useBids(batchId, 'farmer');
  const { routes } = useRoutes();
  const privateTerms = useBatchPrivateTerms(batchId);
  const advisory = useBatchAdvisory(batchId);

  const batch = batches.find((b) => b.batch_id === batchId);
  const partyUids = [
    batch?.farmer_id,
    ...bids.map((b) => b.buyer_id),
    ...routes.map((r) => r.transporter_id),
  ];
  const { usersMap, getUserDisplayName } = useMarketplaceUsers(partyUids);

  const [selectedBidId, setSelectedBidId] = useState<string>('');
  const [selectedRouteId, setSelectedRouteId] = useState<string>('');
  const [feeMode, setFeeMode] = useState<MandiFeeMode>('karnataka_statutory');
  const [rationaleLang, setRationaleLang] = useState<PreferredLanguage>(
    profile?.preferred_language || 'en'
  );
  const [bookingInProgress, setBookingInProgress] = useState(false);
  const [bookingError, setBookingError] = useState<string | null>(null);
  const [bookingSuccess, setBookingSuccess] = useState<string | null>(null);

  const [publishing, setPublishing] = useState(false);
  const [editingFloor, setEditingFloor] = useState(false);
  const [draftFloorPrice, setDraftFloorPrice] = useState<number>(2000);
  const [floorSaveMsg, setFloorSaveMsg] = useState<string | null>(null);

  const [simulationRunning, setSimulationRunning] = useState(false);
  const [simulationStage, setSimulationStage] = useState(0);
  const [simulationError, setSimulationError] = useState<string | null>(null);
  const [simulationNotice, setSimulationNotice] = useState<string | null>(null);
  const [engineOnline, setEngineOnline] = useState<boolean | null>(null);

  const availableRoutes = routes.filter((r) => r.status === 'AVAILABLE');
  const openBids = bids.filter((b) => b.status === 'OPEN');

  const selectedBid = bids.find((b) => b.bid_id === selectedBidId);
  const selectedRoute = routes.find((r) => r.route_id === selectedRouteId);
  const isExFarmSelected = selectedBid?.delivery_term === 'EX_FARM';

  const currentFloorPrice =
    privateTerms?.floor_price_per_qtl ?? batch?.floor_price_per_qtl;
  const displayLoc = privateTerms?.exact_pickup_location ?? batch?.location;
  const recommendations = advisory?.recommendations ?? batch?.ai_recommendations ?? [];
  const rejectedBids = advisory?.rejected_bids ?? batch?.rejected_bids ?? [];

  const bidCount = batch?.bid_count ?? openBids.length;
  const canEditFloorPrice =
    batch?.status === 'DRAFT' ||
    (batch?.status === 'PENDING_SIMULATION' && bidCount === 0);

  useEffect(() => {
    if (typeof currentFloorPrice === 'number') {
      setDraftFloorPrice(currentFloorPrice);
    }
  }, [currentFloorPrice]);

  useEffect(() => {
    if (
      batch?.status === 'DRAFT' ||
      batch?.status === 'PENDING_SIMULATION' ||
      batch?.status === 'LISTED_ACTIVE'
    ) {
      checkEngineHealth().then(setEngineOnline);
    }
  }, [batch?.status]);

  useEffect(() => {
    if (!simulationRunning) return;
    const timer = setTimeout(() => {
      setSimulationStage((prev) => Math.min(prev + 1, SIMULATION_STAGES.length - 1));
    }, SIMULATION_STAGES[simulationStage]?.duration || 3000);
    return () => clearTimeout(timer);
  }, [simulationRunning, simulationStage]);

  const handleRunSimulation = async () => {
    if (!batchId || !user) return;
    setSimulationRunning(true);
    setSimulationStage(0);
    setSimulationError(null);
    setSimulationNotice(null);

    try {
      let idToken = '';
      if (isLiveFirebaseConfigured && auth?.currentUser) {
        idToken = await auth.currentUser.getIdToken();
      } else {
        throw new Error(
          'Live Firebase Auth token required for FastAPI /simulate. Ensure Anonymous or user login is active.'
        );
      }

      const result = await runSimulation(batchId, idToken, 'manual', feeMode);
      setSimulationStage(SIMULATION_STAGES.length - 1);
      setSimulationRunning(false);
      setSimulationNotice(result.message);
    } catch (err: any) {
      setSimulationError(err.detail || err.message || 'Simulation failed.');
      setSimulationRunning(false);
    }
  };

  const handlePublish = async () => {
    if (!batch) return;
    try {
      setPublishing(true);
      setSimulationError(null);
      await publishBatchToMarketplace(batch.batch_id);
      setSimulationNotice('Batch published to LISTED_ACTIVE on the marketplace.');
    } catch (err: any) {
      setSimulationError(err?.detail || err?.message || 'Publish failed.');
    } finally {
      setPublishing(false);
    }
  };

  const handleSaveFloorPrice = async () => {
    if (!batch) return;
    try {
      setFloorSaveMsg(null);
      await updateBatchPrivateTerms(batch.batch_id, Number(draftFloorPrice));
      setEditingFloor(false);
      setFloorSaveMsg('Sealed floor price updated.');
      setTimeout(() => setFloorSaveMsg(null), 2500);
    } catch (err: any) {
      setFloorSaveMsg(err?.message || 'Failed to update sealed floor price.');
    }
  };

  const canConfirmDeal =
    Boolean(batch && selectedBid) && (isExFarmSelected || Boolean(selectedRoute));

  const handleConfirmDeal = async () => {
    if (!batch || !selectedBid || (!isExFarmSelected && !selectedRoute)) return;
    try {
      setBookingInProgress(true);
      setBookingError(null);
      const dealId = await acceptDeal(
        batch,
        selectedBid,
        isExFarmSelected ? null : selectedRoute || null
      );
      setBookingSuccess(dealId);
    } catch (err: any) {
      setBookingError(err?.detail || err?.message || 'Deal booking failed.');
    } finally {
      setBookingInProgress(false);
    }
  };

  if (!batch) {
    return (
      <div className="max-w-4xl mx-auto px-4 py-16 text-center space-y-4">
        <AlertCircle className="w-12 h-12 text-slate-400 mx-auto" />
        <h2 className="text-xl font-bold text-slate-800">Harvest Batch Not Found</h2>
        <Link
          to="/farmer"
          className="inline-flex items-center text-emerald-600 font-semibold text-sm hover:underline"
        >
          <ArrowLeft className="w-4 h-4 mr-1" /> Return to Dashboard
        </Link>
      </div>
    );
  }

  const cropName = CROP_CATALOG[batch.crop_id]?.display_name || batch.crop_id;
  const varietyLabel =
    batch.variety === 'other' && batch.custom_variety
      ? batch.custom_variety
      : batch.variety;
  const isMatchedOrFulfilled =
    batch.status === 'MATCHED_IN_TRANSIT' || batch.status === 'FULFILLED';
  const showSimControls =
    batch.status === 'DRAFT' ||
    batch.status === 'PENDING_SIMULATION' ||
    batch.status === 'LISTED_ACTIVE';

  return (
    <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-4 sm:py-8 space-y-5 sm:space-y-8">
      {/* Header & Simulation Controls */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="space-y-1">
          <Link
            to="/farmer"
            className="inline-flex items-center text-xs font-semibold text-slate-500 hover:text-slate-800 mb-1"
          >
            <ArrowLeft className="w-3.5 h-3.5 mr-1" /> Back to Harvest Inventory
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl sm:text-3xl font-extrabold text-slate-900 tracking-tight">
              {cropName} — {varietyLabel}
            </h1>
            <span className="px-2.5 sm:px-3 py-1 rounded-full text-[11px] sm:text-xs font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">
              {batch.status}
            </span>
            {batch.simulation_state && (
              <span className="px-2.5 py-1 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-700">
                Sim: {batch.simulation_state}
              </span>
            )}
          </div>
        </div>

        {showSimControls && (
          <div className="flex flex-col sm:flex-row sm:flex-wrap items-stretch sm:items-center gap-2">
            <select
              aria-label="Mandi Fee Schedule Mode"
              value={feeMode}
              onChange={(e) => setFeeMode(e.target.value as MandiFeeMode)}
              className="w-full sm:w-auto py-2.5 sm:py-2 px-3 rounded-xl border border-slate-300 text-xs font-semibold bg-white"
            >
              <option value="karnataka_statutory">KA Statutory Mode (0% Cess/Comm)</option>
              <option value="passthrough_estimate">Passthrough Stress Test (3.75%)</option>
            </select>

            <button
              onClick={handleRunSimulation}
              disabled={simulationRunning || engineOnline === false}
              className="w-full sm:w-auto justify-center px-4 py-2.5 bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-700 hover:to-indigo-700 disabled:from-slate-400 disabled:to-slate-500 text-white rounded-xl text-xs font-bold shadow-md flex items-center space-x-2"
            >
              {simulationRunning ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Sparkles className="w-4 h-4" />
              )}
              <span>{simulationRunning ? 'Simulating...' : 'Run CrewAI Simulation'}</span>
            </button>

            {(batch.status === 'DRAFT' || batch.status === 'PENDING_SIMULATION') && (
              <button
                onClick={handlePublish}
                disabled={simulationRunning || publishing}
                className="w-full sm:w-auto justify-center px-4 py-2.5 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-60 text-white rounded-xl text-xs font-bold flex items-center space-x-1.5"
              >
                <Send className="w-3.5 h-3.5" />
                <span>{publishing ? 'Publishing...' : 'Publish to Marketplace'}</span>
              </button>
            )}
          </div>
        )}
      </div>

      {/* Overview Card */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-4 sm:p-6 grid grid-cols-2 sm:grid-cols-5 gap-3 sm:gap-4 text-xs">
        <div>
          <span className="text-slate-400 font-medium block">Harvest Volume</span>
          <span className="text-base font-extrabold text-slate-900 mt-0.5 block">
            {batch.quantity_qtl} Quintals
          </span>
        </div>
        <div>
          <div className="flex items-center justify-between">
            <span className="text-slate-400 font-medium flex items-center gap-1">
              <Lock className="w-3 h-3 text-emerald-600" />
              <span>Floor Reserve</span>
            </span>
            {canEditFloorPrice && !editingFloor && (
              <button
                type="button"
                onClick={() => setEditingFloor(true)}
                className="text-emerald-700 hover:text-emerald-900 flex items-center gap-0.5 text-[11px] font-bold"
              >
                <Pencil className="w-3 h-3" /> Edit
              </button>
            )}
          </div>
          {editingFloor && canEditFloorPrice ? (
            <div className="mt-1 flex items-center gap-1">
              <input
                type="number"
                min="0"
                step="50"
                value={draftFloorPrice}
                onChange={(e) => setDraftFloorPrice(Number(e.target.value))}
                className="w-24 px-2 py-1 rounded-lg border border-emerald-300 text-xs font-bold"
              />
              <button
                type="button"
                onClick={handleSaveFloorPrice}
                className="px-2 py-1 bg-emerald-600 text-white rounded-lg text-[11px] font-bold"
              >
                Save
              </button>
            </div>
          ) : (
            <span className="text-base font-extrabold text-emerald-700 mt-0.5 block">
              {typeof currentFloorPrice === 'number'
                ? `${formatINR(currentFloorPrice)} / qtl`
                : 'Sealed'}
            </span>
          )}
          {!canEditFloorPrice && (
            <span className="text-[10px] text-slate-400 block mt-0.5">
              Locked once listed or bid upon
            </span>
          )}
          {floorSaveMsg && (
            <span className="text-[10px] text-emerald-700 block mt-0.5">{floorSaveMsg}</span>
          )}
        </div>
        <div>
          <span className="text-slate-400 font-medium block">Harvest Date</span>
          <span className="text-base font-extrabold text-slate-900 mt-0.5 block">
            {batch.harvest_date}
          </span>
        </div>
        <div>
          <span className="text-slate-400 font-medium block">
            {privateTerms?.exact_pickup_location ? 'Exact Farmgate GPS' : 'Coarse Location'}
          </span>
          <span className="text-sm font-bold text-slate-900 mt-0.5 block">
            {displayLoc?.village}, {displayLoc?.district}
          </span>
          {displayLoc && (
            <span className="text-[10px] text-slate-400 flex items-center mt-0.5">
              <MapPin className="w-2.5 h-2.5 mr-0.5" />
              {displayLoc.lat.toFixed(4)}° N, {displayLoc.lng.toFixed(4)}° E
            </span>
          )}
        </div>
        <div>
          <span className="text-slate-400 font-medium block">Farmer</span>
          <span className="text-base font-extrabold text-slate-900 mt-0.5 block">
            {getUserDisplayName(batch.farmer_id, profile?.name || 'Farmer')}
          </span>
        </div>
      </div>

      {/* Simulation Progress / Alerts */}
      {simulationRunning && (
        <div className="bg-gradient-to-br from-indigo-950 via-violet-950 to-slate-900 rounded-2xl p-6 space-y-4 text-white">
          <div className="flex items-center space-x-3">
            <Brain className="w-6 h-6 text-violet-300 animate-pulse" />
            <h3 className="text-base font-extrabold">Sequential 3-Agent CrewAI Execution</h3>
          </div>
          <div className="space-y-2">
            {SIMULATION_STAGES.map((stage, idx) => (
              <div
                key={idx}
                className={`p-2.5 rounded-xl text-xs flex items-center space-x-2 ${
                  idx === simulationStage
                    ? 'bg-violet-500/20 text-violet-100'
                    : idx < simulationStage
                    ? 'bg-emerald-500/15 text-emerald-200'
                    : 'text-slate-400'
                }`}
              >
                {idx < simulationStage ? (
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                ) : (
                  <Loader2 className="w-4 h-4 animate-spin" />
                )}
                <span>{stage.label}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {simulationError && (
        <div className="p-4 rounded-2xl bg-red-50 border border-red-200 text-red-900 text-xs flex items-center space-x-2">
          <AlertTriangle className="w-4 h-4 text-red-600 shrink-0" />
          <span>{simulationError}</span>
        </div>
      )}

      {simulationNotice && !simulationRunning && (
        <div className="p-4 rounded-2xl bg-emerald-50 border border-emerald-200 text-emerald-900 text-xs flex items-center space-x-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{simulationNotice}</span>
        </div>
      )}

      {/* SECTION 1: ALL-3-CHANNEL AI RECOMMENDATIONS */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div className="flex items-center space-x-2">
            <Sparkles className="w-5 h-5 text-emerald-600" />
            <h2 className="text-base font-bold text-slate-900">
              AI Co-Pilot Recommendation Cards (All 3 Channels)
            </h2>
          </div>

          <div className="flex items-center space-x-1 bg-slate-100 p-1 rounded-xl text-[11px] font-bold">
            {(['en', 'kn', 'hi', 'mr'] as PreferredLanguage[]).map((lang) => (
              <button
                key={lang}
                onClick={() => setRationaleLang(lang)}
                className={`px-2.5 py-1 rounded-lg uppercase ${
                  rationaleLang === lang
                    ? 'bg-white text-emerald-800 shadow-sm'
                    : 'text-slate-500'
                }`}
              >
                {lang}
              </button>
            ))}
          </div>
        </div>

        {recommendations.length > 0 ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {recommendations.map((rec, idx) => {
              const localizedText =
                rationaleLang === 'en'
                  ? rec.economic_rationale
                  : rec.economic_rationale_localized?.[rationaleLang] || rec.economic_rationale;
              return (
                <div
                  key={idx}
                  className={`p-5 rounded-2xl border transition-all ${
                    idx === 0
                      ? 'border-emerald-500 bg-emerald-50/40 ring-1 ring-emerald-500/30'
                      : 'border-slate-200 bg-slate-50/50'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={`text-[10px] font-extrabold px-2 py-0.5 rounded-full uppercase ${
                        idx === 0
                          ? 'bg-emerald-600 text-white'
                          : 'bg-slate-200 text-slate-700'
                      }`}
                    >
                      Rank #{rec.rank}
                    </span>
                    <span
                      className={`text-[10px] font-bold px-2 py-0.5 rounded-md flex items-center space-x-1 ${
                        rec.channel_type === 'DIRECT_BUYER'
                          ? 'bg-blue-100 text-blue-800'
                          : rec.channel_type === 'COLD_STORAGE'
                          ? 'bg-cyan-100 text-cyan-800'
                          : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      {rec.channel_type === 'COLD_STORAGE' && <Snowflake className="w-3 h-3" />}
                      <span>{rec.channel_type.replace('_', ' ')}</span>
                    </span>
                  </div>

                  <div className="mt-2">
                    <div className="text-sm font-bold text-slate-900">{rec.channel_name}</div>
                    <div className="flex flex-wrap gap-1.5 mt-1">
                      <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-700">
                        {rec.delivery_term}
                      </span>
                      <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-700">
                        {rec.dispatch_mode} ({rec.trips_required} trip
                        {rec.trips_required > 1 ? 's' : ''})
                      </span>
                      {rec.is_backhaul && (
                        <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-green-100 text-green-800">
                          27.5% Backhaul Saved
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="mt-3">
                    <div className="text-2xl font-black text-emerald-800">
                      {formatINR(rec.net_realization)}
                    </div>
                    <div className="text-[11px] font-semibold text-emerald-700">
                      Effective: {formatINR(rec.effective_price_per_qtl)} / qtl
                    </div>
                  </div>

                  <div className="mt-3 pt-3 border-t border-slate-200/60 space-y-1 text-[11px] text-slate-600">
                    <div className="flex justify-between">
                      <span>Gross Revenue:</span>
                      <span className="font-semibold text-emerald-700">
                        {formatINR(rec.gross_revenue)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span>Logistics Cost:</span>
                      <span className="text-red-600">−{formatINR(rec.c_logistics)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span>Mandi Handling ({rec.mandi_fee_mode}):</span>
                      <span className="text-red-600">−{formatINR(rec.c_mandi)}</span>
                    </div>
                    <div className="flex justify-between">
                      <span>Transit Shrinkage ({rec.distance_km} km):</span>
                      <span className="text-red-600">−{formatINR(rec.c_shrinkage)}</span>
                    </div>
                    {rec.c_holding > 0 && (
                      <div className="flex justify-between">
                        <span>Cold Storage Holding Cost:</span>
                        <span className="text-cyan-700">−{formatINR(rec.c_holding)}</span>
                      </div>
                    )}
                    <div className="flex justify-between">
                      <span>Trust Penalty (Buyer + Trans):</span>
                      <span className="text-amber-700">−{formatINR(rec.p_trust)}</span>
                    </div>
                  </div>

                  {rec.statutory_note && (
                    <div className="mt-2 p-2 rounded-lg bg-slate-100 text-[10px] text-slate-600 flex items-start space-x-1">
                      <Scale className="w-3 h-3 text-slate-500 shrink-0 mt-0.5" />
                      <span>{rec.statutory_note}</span>
                    </div>
                  )}

                  {rec.warnings && rec.warnings.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {rec.warnings.map((w, wIdx) => (
                        <span
                          key={wIdx}
                          className="text-[10px] font-bold px-2 py-0.5 rounded bg-amber-100 text-amber-800"
                        >
                          ⚠ {w}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="mt-3 pt-2 text-[11px] text-slate-600 border-t border-slate-100">
                    "{localizedText}"
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="p-6 rounded-2xl bg-slate-50 border border-slate-200 text-center space-y-2">
            <Info className="w-7 h-7 text-slate-400 mx-auto" />
            <div className="text-xs font-bold text-slate-700">
              No Automated AI Recommendations Yet
            </div>
            <p className="text-xs text-slate-500">
              {batch.simulation_state === 'AWAITING_BIDS'
                ? 'Simulation promoted batch to LISTED_ACTIVE and skipped CrewAI because 0 eligible bids passed Trust & Floor checks.'
                : 'Click "Run CrewAI Simulation" above once buyers place bids, or book manually below.'}
            </p>
          </div>
        )}

        {/* Rejected Bids Transparency */}
        {rejectedBids.length > 0 && (
          <div className="pt-3 border-t border-slate-100">
            <h4 className="text-xs font-bold text-slate-700 mb-2">
              Filtered Out Bids ({rejectedBids.length})
            </h4>
            <div className="flex flex-wrap gap-2">
              {rejectedBids.map((rb, i) => (
                <span
                  key={i}
                  className="px-2.5 py-1 rounded-lg bg-red-50 border border-red-200 text-[11px] text-red-800"
                >
                  Bid {rb.bid_id}: <strong>{rb.reason}</strong>
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* SECTION 2: TRANSACTIONAL DEAL BOOKING DESK */}
      <div className="space-y-6">
        <div>
          <h2 className="text-lg font-bold text-slate-900">
            Book Deal (Atomic Lock + Isolated OTP Secrets)
          </h2>
          <p className="text-xs text-slate-500">
            EX_FARM bids require only the buyer bid. FOR_MANDI bids pair with an eligible
            transporter route (up to 3 split-load trips).
          </p>
        </div>

        {bookingSuccess && (
          <div className="p-5 rounded-2xl bg-emerald-50 border border-emerald-300 text-emerald-950 space-y-2">
            <div className="flex items-center space-x-2 font-extrabold">
              <CheckCircle2 className="w-5 h-5 text-emerald-600" />
              <span>Deal Locked Atomically ({bookingSuccess})</span>
            </div>
            <Link
              to="/farmer"
              className="inline-block px-4 py-2 bg-emerald-700 text-white rounded-xl text-xs font-bold"
            >
              View Your Isolated Farmgate OTP in Dashboard
            </Link>
          </div>
        )}

        {bookingError && (
          <div className="p-4 rounded-xl bg-red-50 border border-red-200 text-xs text-red-800 font-semibold">
            {bookingError}
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Open Bids */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="flex items-center space-x-2">
                <Store className="w-5 h-5 text-blue-600" />
                <h3 className="text-sm font-bold text-slate-900">Step 1: Select Buyer Bid</h3>
              </div>
              <span className="text-xs text-slate-500">{openBids.length} Open</span>
            </div>

            {openBids.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">
                No open bids submitted yet.
              </div>
            ) : (
              <div className="space-y-3">
                {openBids.map((bid) => {
                  const isSelected = selectedBidId === bid.bid_id;
                  const buyerUser = usersMap[bid.buyer_id];
                  const buyerLabel = getUserDisplayName(
                    bid.buyer_id,
                    `Buyer ${bid.buyer_id.slice(-6)}`
                  );
                  const buyerStatus = buyerUser?.user_status ?? 'PROVISIONAL';
                  const buyerTrust = buyerUser?.trust_score ?? 3.5;
                  return (
                    <div
                      key={bid.bid_id}
                      onClick={() => !isMatchedOrFulfilled && setSelectedBidId(bid.bid_id)}
                      className={`p-4 rounded-xl border text-xs cursor-pointer transition-all ${
                        isSelected
                          ? 'border-blue-600 bg-blue-50/70 ring-2 ring-blue-500/20'
                          : 'border-slate-200'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-bold text-slate-900 text-sm">
                          {formatINR(bid.offered_price_per_qtl)} / qtl
                        </span>
                        <div className="flex items-center gap-1.5">
                          <span className="px-2 py-0.5 rounded bg-slate-100 font-semibold text-[10px]">
                            Rev {bid.bid_revision ?? 0}/3
                          </span>
                          <span className="px-2 py-0.5 rounded bg-slate-100 font-semibold text-[10px]">
                            {bid.delivery_term}
                          </span>
                        </div>
                      </div>
                      <div className="mt-2 flex items-center justify-between text-slate-600">
                        <span>
                          {buyerLabel} ({buyerStatus})
                        </span>
                        <span className="flex items-center text-amber-600 font-semibold">
                          <Star className="w-3.5 h-3.5 fill-amber-500 mr-1" />
                          {buyerTrust.toFixed(1)}★
                        </span>
                      </div>
                      {bid.delivery_location && (
                        <div className="mt-1 text-[11px] text-slate-500">
                          Delivery: {bid.delivery_location.village},{' '}
                          {bid.delivery_location.district}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Available Routes */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="flex items-center space-x-2">
                <Truck className="w-5 h-5 text-amber-600" />
                <h3 className="text-sm font-bold text-slate-900">
                  Step 2: Select Freight Route {isExFarmSelected ? '(Optional for EX_FARM)' : ''}
                </h3>
              </div>
              <span className="text-xs text-slate-500">{availableRoutes.length} Available</span>
            </div>

            {isExFarmSelected ? (
              <div className="p-6 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-900">
                EX_FARM selected: Buyer handles farmgate pickup directly with Rs 0 freight &amp; Rs
                0 mandi deductions.
              </div>
            ) : availableRoutes.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">
                No active transporter routes declared yet.
              </div>
            ) : (
              <div className="space-y-3">
                {availableRoutes.map((route) => {
                  const tripsNeeded = computeTripsRequired(batch.quantity_qtl, route.capacity_qtl);
                  const exceedsMax = tripsNeeded > 3;
                  const isSelected = selectedRouteId === route.route_id;
                  const carrierLabel = getUserDisplayName(
                    route.transporter_id,
                    `Carrier ${route.transporter_id.slice(-6)}`
                  );
                  return (
                    <div
                      key={route.route_id}
                      onClick={() =>
                        !isMatchedOrFulfilled && !exceedsMax && setSelectedRouteId(route.route_id)
                      }
                      className={`p-4 rounded-xl border text-xs transition-all ${
                        exceedsMax
                          ? 'opacity-50 cursor-not-allowed border-red-200 bg-red-50/40'
                          : isSelected
                          ? 'cursor-pointer border-amber-600 bg-amber-50/70 ring-2 ring-amber-500/20'
                          : 'cursor-pointer border-slate-200'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="font-bold text-slate-900">
                          {route.origin_location.village} → {route.destination_location.village}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {exceedsMax ? (
                            <span className="px-2 py-0.5 rounded bg-red-100 text-red-800 font-bold text-[10px]">
                              EXCEEDS MAX 3 TRIPS ({tripsNeeded})
                            </span>
                          ) : tripsNeeded > 1 ? (
                            <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-800 font-bold text-[10px]">
                              SPLIT LOAD ({tripsNeeded} trips)
                            </span>
                          ) : null}
                          {route.is_backhaul && (
                            <span className="px-2 py-0.5 rounded bg-green-100 text-green-800 font-bold text-[10px]">
                              Backhaul -27.5%
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="mt-1 text-[11px] text-slate-500">{carrierLabel}</div>
                      <div className="mt-1.5 flex justify-between text-slate-600">
                        <span>
                          Trip 1 Est:{' '}
                          <strong className="text-emerald-800">
                            {formatINR(route.estimated_trip1_price)}
                          </strong>
                        </span>
                        <span>
                          {route.declared_distance_km} km • Cap {route.capacity_qtl} qtl
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {!isMatchedOrFulfilled && (
          <div className="bg-slate-900 rounded-2xl p-5 sm:p-6 text-white flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-4">
            <div>
              <h4 className="text-base font-bold">Confirm Deal Atomically</h4>
              <p className="text-xs text-slate-400">
                {selectedBid
                  ? isExFarmSelected
                    ? `Booking EX_FARM with ${getUserDisplayName(
                        selectedBid.buyer_id,
                        'Buyer'
                      )} at ${formatINR(selectedBid.offered_price_per_qtl)}/qtl`
                    : selectedRoute
                    ? `Pairing ${getUserDisplayName(
                        selectedBid.buyer_id,
                        'Buyer'
                      )} + ${getUserDisplayName(
                        selectedRoute.transporter_id,
                        'Carrier'
                      )} (${computeTripsRequired(batch.quantity_qtl, selectedRoute.capacity_qtl)} trip(s))`
                    : 'Select an eligible transporter route for FOR_MANDI delivery.'
                  : 'Select a buyer bid to proceed.'}
              </p>
            </div>
            <button
              onClick={handleConfirmDeal}
              disabled={!canConfirmDeal || bookingInProgress}
              className="w-full sm:w-auto justify-center px-6 py-3 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-bold text-sm rounded-xl flex items-center space-x-2 shrink-0"
            >
              <span>{bookingInProgress ? 'Booking...' : 'Accept Offer & Lock Deal'}</span>
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
