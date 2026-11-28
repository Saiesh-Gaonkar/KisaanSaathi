import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import {
  useBatches,
  useBatchAdvisory,
  useBatchPrivateTerms,
  useDeals,
  useDealSecret,
  useMarketplaceUsers,
  usePlots,
} from '../../hooks/useRealtime';
import {
  CROP_CATALOG,
  CROP_LIST,
  KARNATAKA_LOCATION_PRESETS,
  convertToQtl,
} from '../../data/cropCatalog';
import {
  registerHarvestBatch,
  publishBatchToMarketplace,
  formatINR,
  submitDealReview,
  confirmDealPayment,
  cancelDeal,
  requestUserTelegramDeepLink,
} from '../../services/firebase';
import { LocationPicker } from '../shared/LocationPicker';
import { PlotManagerPanel } from '../PlotManagerPanel';
import { VoiceAdvisorDrawer } from '../VoiceAdvisorDrawer';
import type {
  BatchStatus,
  CropId,
  DealAndReview,
  InputWeightUnit,
  InventoryBatch,
  UnifiedLocation,
} from '../../types';
import {
  Sprout,
  Plus,
  ArrowUpRight,
  Clock,
  CheckCircle2,
  Truck,
  Star,
  Send,
  Sparkles,
  KeyRound,
  Boxes,
  Warehouse,
  MapPin,
  AlertTriangle,
  MessageCircle,
  Droplets,
  Lock,
  Mic,
} from 'lucide-react';

const FarmerDealCard: React.FC<{
  deal: DealAndReview;
  getUserDisplayName: (uid?: string | null, fallback?: string) => string;
}> = ({ deal, getUserDisplayName }) => {
  const secret = useDealSecret(deal.deal_id, 'farmer');
  const [buyerRating, setBuyerRating] = useState(5);
  const [transporterRating, setTransporterRating] = useState(5);
  const [submitting, setSubmitting] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [error, setError] = useState('');

  const farmgateVerified =
    deal.verification_status?.farmgate_verified ??
    deal.verification_pins?.farmgate_verified ??
    false;
  const scaleVerified =
    deal.verification_status?.scale_verified ??
    deal.verification_pins?.scale_verified ??
    false;

  const handleRateBuyer = async () => {
    try {
      setSubmitting(true);
      setError('');
      await submitDealReview(deal.deal_id, 'buyer', buyerRating, deal.buyer_id, 'farmer');
    } catch (e: any) {
      setError(e?.detail || e?.message || 'Rating failed.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleRateTransporter = async () => {
    if (!deal.transporter_id) return;
    try {
      setSubmitting(true);
      setError('');
      await submitDealReview(
        deal.deal_id,
        'transporter',
        transporterRating,
        deal.transporter_id,
        'farmer'
      );
    } catch (e: any) {
      setError(e?.detail || e?.message || 'Rating failed.');
    } finally {
      setSubmitting(false);
    }
  };

  const handlePaymentAction = async (
    status: 'FARMER_CONFIRMED_RECEIVED' | 'DISPUTED'
  ) => {
    try {
      setActionBusy(true);
      setError('');
      await confirmDealPayment(deal.deal_id, status);
    } catch (e: any) {
      setError(e?.detail || e?.message || 'Payment update failed.');
    } finally {
      setActionBusy(false);
    }
  };

  const handleCancelDeal = async () => {
    const reason = window.prompt(
      'Reason for cancelling this matched deal:',
      'Farmer requested cancellation'
    );
    if (!reason) return;
    try {
      setActionBusy(true);
      setError('');
      await cancelDeal(deal.deal_id, reason);
    } catch (e: any) {
      setError(e?.detail || e?.message || 'Could not cancel deal.');
    } finally {
      setActionBusy(false);
    }
  };

  const buyerDone = deal.ratings?.farmer_to_buyer != null;
  const transDone = deal.ratings?.farmer_to_transporter != null;
  const cropName = deal.crop_id
    ? CROP_CATALOG[deal.crop_id]?.display_name || deal.crop_id
    : 'Produce Lot';

  return (
    <div
      className={`p-5 rounded-2xl border transition-all ${
        deal.status === 'FULFILLED'
          ? 'border-purple-200 bg-purple-50/30'
          : deal.status === 'DISPUTED' || deal.status === 'CANCELLED'
          ? 'border-red-200 bg-red-50/30'
          : 'border-amber-200 bg-amber-50/30'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <span className="text-xs font-bold text-slate-900">
            {cropName} {deal.quantity_qtl ? `(${deal.quantity_qtl} qtl)` : ''} • {deal.delivery_term}
          </span>
          <div className="text-xs text-slate-500 mt-0.5">
            Agreed Price:{' '}
            <span className="font-semibold text-emerald-700">
              {formatINR(deal.agreed_price_per_qtl)}/qtl
            </span>
            {deal.trips_required > 1 && (
              <span className="ml-2 text-[10px] font-bold text-amber-700">
                ({deal.trips_required} split trips)
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-col items-end gap-1">
          <span
            className={`text-[10px] font-bold px-2.5 py-1 rounded-full uppercase ${
              deal.status === 'FULFILLED'
                ? 'bg-purple-100 text-purple-800'
                : deal.status === 'DISPUTED' || deal.status === 'CANCELLED'
                ? 'bg-red-100 text-red-800'
                : 'bg-amber-100 text-amber-800'
            }`}
          >
            {deal.status}
          </span>
          {deal.payment_status && (
            <span className="text-[10px] font-semibold text-slate-500">
              Pay: {deal.payment_status}
            </span>
          )}
        </div>
      </div>

      {/* Isolated Farmer Farmgate OTP ONLY */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 sm:gap-3 mt-4 pt-3 border-t border-slate-200/60">
        <div className="p-3 bg-white rounded-xl border border-slate-200">
          <span className="text-[10px] uppercase font-bold text-slate-500 block">
            1. Your Farmgate Pickup OTP
          </span>
          <div className="text-lg font-mono font-extrabold text-slate-900 tracking-widest mt-0.5">
            {secret?.farmgate_otp || '••••'}
          </div>
          <div className="text-[10px] mt-1">
            {farmgateVerified ? (
              <span className="text-emerald-600 font-bold flex items-center">
                <CheckCircle2 className="w-3 h-3 mr-1 inline" />
                Verified at pickup
              </span>
            ) : (
              <span className="text-amber-600 font-medium">
                {deal.delivery_term === 'EX_FARM'
                  ? 'Share with Buyer at farmgate pickup'
                  : 'Share with Transporter at farm loading'}
              </span>
            )}
          </div>
        </div>

        <div className="p-3 bg-white rounded-xl border border-slate-200">
          <span className="text-[10px] uppercase font-bold text-slate-500 block">
            2. Delivery Scale Custody
          </span>
          <div className="text-xs font-semibold text-slate-700 mt-1.5">
            {deal.delivery_term === 'EX_FARM'
              ? 'Completed at Farmgate'
              : scaleVerified
              ? 'Weighbridge Verified'
              : 'Held by Buyer (Isolated Secret)'}
          </div>
          <div className="text-[10px] mt-1">
            {scaleVerified ? (
              <span className="text-emerald-600 font-bold flex items-center">
                <CheckCircle2 className="w-3 h-3 mr-1 inline" /> Fulfilled
              </span>
            ) : (
              <span className="text-slate-400">Protected until delivery</span>
            )}
          </div>
        </div>
      </div>

      <div className="mt-3 text-xs text-slate-600 flex justify-between items-center">
        <div>
          Buyer:{' '}
          <span className="font-semibold text-slate-800">
            {getUserDisplayName(deal.buyer_id, 'Wholesaler')}
          </span>
        </div>
        {deal.delivery_term === 'FOR_MANDI' && (
          <div>
            Transporter:{' '}
            <span className="font-semibold text-slate-800">
              {getUserDisplayName(deal.transporter_id, 'Carrier')}
            </span>
          </div>
        )}
      </div>

      {error && <div className="mt-2 text-[11px] text-red-600 font-medium">{error}</div>}

      {/* Payment Confirmation / Dispute & Deal Cancel Controls */}
      {deal.status === 'MATCHED' && (
        <div className="mt-3 pt-2.5 border-t border-slate-200/60 flex justify-end">
          <button
            type="button"
            disabled={actionBusy}
            onClick={handleCancelDeal}
            className="px-3 py-1 bg-slate-100 hover:bg-red-50 hover:text-red-700 text-slate-700 rounded-lg text-[11px] font-semibold border border-slate-200"
          >
            Cancel Matched Deal
          </button>
        </div>
      )}

      {deal.status === 'FULFILLED' &&
        deal.payment_status !== 'FARMER_CONFIRMED_RECEIVED' &&
        deal.payment_status !== 'DISPUTED' && (
          <div className="mt-3 pt-3 border-t border-slate-200/60 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => handlePaymentAction('FARMER_CONFIRMED_RECEIVED')}
              className="flex-1 py-1.5 px-3 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-[11px] font-bold"
            >
              Confirm Payment Received
            </button>
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => handlePaymentAction('DISPUTED')}
              className="py-1.5 px-3 bg-red-50 hover:bg-red-100 text-red-700 border border-red-200 rounded-lg text-[11px] font-bold"
            >
              Dispute Payment
            </button>
          </div>
        )}

      {/* Review Prompt (Only after FULFILLED) */}
      {deal.status === 'FULFILLED' &&
        (!buyerDone || (deal.delivery_term === 'FOR_MANDI' && !transDone)) && (
          <div className="mt-4 pt-3 border-t border-purple-200 space-y-2.5">
            <div className="text-xs font-bold text-purple-900">
              Leave Trade Reviews (Bayesian Trust Score)
            </div>
            {!buyerDone ? (
              <div className="flex items-center justify-between gap-2 text-xs">
                <div className="flex items-center space-x-1">
                  <span>Buyer:</span>
                  {[1, 2, 3, 4, 5].map((star) => (
                    <button
                      key={star}
                      type="button"
                      onClick={() => setBuyerRating(star)}
                      className="p-0.5"
                    >
                      <Star
                        className={`w-4 h-4 ${
                          buyerRating >= star ? 'text-amber-500 fill-amber-400' : 'text-slate-300'
                        }`}
                      />
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={handleRateBuyer}
                  className="px-3 py-1 bg-purple-700 hover:bg-purple-800 text-white rounded-lg text-[11px] font-semibold"
                >
                  Rate Buyer
                </button>
              </div>
            ) : (
              <div className="text-[11px] text-emerald-700 font-semibold">
                ✓ Buyer rated ({deal.ratings.farmer_to_buyer}★)
              </div>
            )}

            {deal.delivery_term === 'FOR_MANDI' &&
              deal.transporter_id &&
              (!transDone ? (
                <div className="flex items-center justify-between gap-2 text-xs">
                  <div className="flex items-center space-x-1">
                    <span>Transporter:</span>
                    {[1, 2, 3, 4, 5].map((star) => (
                      <button
                        key={star}
                        type="button"
                        onClick={() => setTransporterRating(star)}
                        className="p-0.5"
                      >
                        <Star
                          className={`w-4 h-4 ${
                            transporterRating >= star
                              ? 'text-amber-500 fill-amber-400'
                              : 'text-slate-300'
                          }`}
                        />
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={handleRateTransporter}
                    className="px-3 py-1 bg-amber-600 hover:bg-amber-700 text-white rounded-lg text-[11px] font-semibold"
                  >
                    Rate Transporter
                  </button>
                </div>
              ) : (
                <div className="text-[11px] text-emerald-700 font-semibold">
                  ✓ Transporter rated ({deal.ratings.farmer_to_transporter}★)
                </div>
              ))}
          </div>
        )}
    </div>
  );
};

const getStatusBadge = (status: BatchStatus) => {
  switch (status) {
    case 'DRAFT':
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-100 text-slate-700">
          DRAFT
        </span>
      );
    case 'PENDING_SIMULATION':
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-100 text-amber-800 border border-amber-200 flex items-center space-x-1">
          <Clock className="w-3 h-3 animate-spin mr-1 text-amber-600" />
          <span>PENDING SIMULATION</span>
        </span>
      );
    case 'SIMULATING':
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-violet-100 text-violet-800 border border-violet-200 flex items-center space-x-1">
          <Clock className="w-3 h-3 animate-spin mr-1 text-violet-600" />
          <span>SIMULATING</span>
        </span>
      );
    case 'LISTED_ACTIVE':
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800 border border-emerald-200 flex items-center space-x-1">
          <span className="w-2 h-2 rounded-full bg-emerald-500 mr-1 animate-pulse"></span>
          <span>LISTED ACTIVE</span>
        </span>
      );
    case 'MATCHED_IN_TRANSIT':
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-100 text-blue-800 border border-blue-200 flex items-center space-x-1">
          <Truck className="w-3 h-3 mr-1 text-blue-600" />
          <span>MATCHED IN TRANSIT</span>
        </span>
      );
    case 'FULFILLED':
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-purple-100 text-purple-800 border border-purple-200 flex items-center space-x-1">
          <CheckCircle2 className="w-3 h-3 mr-1 text-purple-600" />
          <span>FULFILLED</span>
        </span>
      );
    default:
      return (
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-red-100 text-red-800">
          {status}
        </span>
      );
  }
};

const FarmerBatchCard: React.FC<{ batch: InventoryBatch }> = ({ batch }) => {
  const privateTerms = useBatchPrivateTerms(batch.batch_id);
  const advisory = useBatchAdvisory(batch.batch_id);
  const [publishing, setPublishing] = useState(false);
  const [publishErr, setPublishErr] = useState<string | null>(null);

  const cropName = CROP_CATALOG[batch.crop_id]?.display_name || batch.crop_id;
  const varietyLabel =
    batch.variety === 'other' && batch.custom_variety
      ? batch.custom_variety
      : batch.variety;
  const floorPrice = privateTerms?.floor_price_per_qtl ?? batch.floor_price_per_qtl;
  const recommendations = advisory?.recommendations ?? batch.ai_recommendations ?? [];
  const bidCount = batch.bid_count ?? 0;

  const handlePublish = async () => {
    try {
      setPublishing(true);
      setPublishErr(null);
      await publishBatchToMarketplace(batch.batch_id);
    } catch (err: any) {
      setPublishErr(err?.detail || err?.message || 'Failed to publish batch.');
    } finally {
      setPublishing(false);
    }
  };

  return (
    <div className="bg-white rounded-2xl border border-slate-200 shadow-sm hover:shadow-md transition-shadow p-5 flex flex-col justify-between">
      <div className="space-y-3">
        <div className="flex items-start justify-between gap-2">
          <div>
            <span className="text-xs font-bold text-emerald-800 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200">
              {cropName}
            </span>
            <h3 className="text-lg font-extrabold text-slate-900 mt-1.5">{varietyLabel}</h3>
          </div>
          {getStatusBadge(batch.status)}
        </div>

        <div className="space-y-1 text-xs text-slate-600 pt-2 border-t border-slate-100">
          <div className="flex justify-between">
            <span className="text-slate-400">Harvest Volume:</span>
            <span className="font-bold text-slate-900">{batch.quantity_qtl} qtl</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400 flex items-center gap-1">
              <Lock className="w-3 h-3 text-emerald-600" />
              <span>Floor Reserve:</span>
            </span>
            <span className="font-bold text-emerald-700">
              {typeof floorPrice === 'number' ? `${formatINR(floorPrice)} / qtl` : 'Sealed'}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Open Bids:</span>
            <span className="font-semibold text-slate-800">{bidCount}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Location:</span>
            <span>
              {batch.location.village}, {batch.location.district}
            </span>
          </div>
        </div>

        {recommendations.length > 0 ? (
          <div className="p-3 bg-emerald-50/60 rounded-xl border border-emerald-200 text-xs">
            <div className="font-bold text-emerald-900 flex items-center">
              <Sparkles className="w-3.5 h-3.5 mr-1 text-emerald-600" />
              AI Advisory Ready ({recommendations[0].channel_type})
            </div>
            <div className="text-[11px] text-emerald-700 mt-0.5">
              Top Net:{' '}
              <span className="font-bold">
                {formatINR(recommendations[0].net_realization)}
              </span>
            </div>
          </div>
        ) : batch.status === 'DRAFT' || batch.status === 'PENDING_SIMULATION' ? (
          <div className="space-y-1.5">
            <button
              onClick={handlePublish}
              disabled={publishing}
              className="w-full py-1.5 px-3 bg-amber-600 hover:bg-amber-700 disabled:opacity-60 text-white rounded-lg font-semibold text-xs flex items-center justify-center space-x-1"
            >
              <Send className="w-3 h-3" />
              <span>{publishing ? 'Publishing...' : 'Publish to Marketplace'}</span>
            </button>
            {publishErr && <div className="text-[11px] text-red-600">{publishErr}</div>}
          </div>
        ) : null}
      </div>

      <div className="pt-4 mt-4 border-t border-slate-100">
        <Link
          to={`/farmer/batch/${batch.batch_id}`}
          className="w-full py-2.5 px-4 bg-slate-900 hover:bg-slate-800 text-white font-semibold text-xs rounded-xl flex items-center justify-center space-x-2"
        >
          <span>View AI Economics &amp; Book Deals</span>
          <ArrowUpRight className="w-4 h-4" />
        </Link>
      </div>
    </div>
  );
};

const FarmerInventoryRow: React.FC<{ batch: InventoryBatch }> = ({ batch }) => {
  const terms = useBatchPrivateTerms(batch.batch_id);
  const floorPrice = terms?.floor_price_per_qtl ?? batch.floor_price_per_qtl;
  const cropName = CROP_CATALOG[batch.crop_id]?.display_name || batch.crop_id;
  const varietyLabel =
    batch.variety === 'other' && batch.custom_variety
      ? batch.custom_variety
      : batch.variety;

  return (
    <tr className="hover:bg-slate-50">
      <td className="py-4 px-6">
        <div className="font-bold text-slate-900">{cropName}</div>
        <div className="text-[11px] text-slate-400">{varietyLabel}</div>
      </td>
      <td className="py-4 px-4 font-bold">{batch.quantity_qtl} qtl</td>
      <td className="py-4 px-4 font-bold text-emerald-700">
        {typeof floorPrice === 'number' ? `${formatINR(floorPrice)}/qtl` : 'Sealed'}
      </td>
      <td className="py-4 px-4">{getStatusBadge(batch.status)}</td>
      <td className="py-4 px-6 text-right">
        <Link
          to={`/farmer/batch/${batch.batch_id}`}
          className="px-3 py-1.5 bg-slate-900 text-white rounded-lg font-semibold text-[11px]"
        >
          Inspect
        </Link>
      </td>
    </tr>
  );
};

export const FarmerDashboard: React.FC = () => {
  const { profile, sessionUid, isDemoMode } = useAuth();
  const { batches, loading: batchesLoading } = useBatches();
  const { deals } = useDeals('farmer');
  const { plots, loading: plotsLoading } = usePlots(profile?.uid);

  const partyUids = deals.flatMap((d) => [d.buyer_id, d.transporter_id]);
  const { getUserDisplayName } = useMarketplaceUsers(partyUids);

  const [activeTab, setActiveTab] = useState<'batches' | 'inventory' | 'plots'>('batches');
  const [showModal, setShowModal] = useState(false);
  const [cropId, setCropId] = useState<CropId>('tomato');
  const [variety, setVariety] = useState(CROP_CATALOG.tomato.varieties[0]);
  const [customVariety, setCustomVariety] = useState('');
  const [selectedPlotId, setSelectedPlotId] = useState<string>('');
  const [quantity, setQuantity] = useState<number>(40);
  const [inputUnit, setInputUnit] = useState<InputWeightUnit>('qtl');
  const [floorPricePerQtl, setFloorPricePerQtl] = useState<number>(2100);
  const [harvestDate, setHarvestDate] = useState(new Date().toISOString().split('T')[0]);
  const [batchLocation, setBatchLocation] = useState<UnifiedLocation>(
    profile?.location || KARNATAKA_LOCATION_PRESETS.hubballi
  );
  const [dateError, setDateError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [showVoiceDrawer, setShowVoiceDrawer] = useState(false);

  // Telegram Binding State
  const [telegramLinkUrl, setTelegramLinkUrl] = useState<string | null>(null);
  const [telegramError, setTelegramError] = useState<string | null>(null);
  const [telegramLoading, setTelegramLoading] = useState(false);

  const now = new Date();
  const twoDaysAgo = new Date(now.getTime() - 2 * 24 * 60 * 60 * 1000);
  const tomorrow = new Date(now.getTime() + 1 * 24 * 60 * 60 * 1000);
  const minHarvestDate = twoDaysAgo.toISOString().split('T')[0];
  const maxHarvestDate = tomorrow.toISOString().split('T')[0];

  const myBatches = batches.filter((b) => b.farmer_id === profile?.uid);
  const myDeals = deals.filter((d) => d.farmer_id === profile?.uid);
  const canonicalQtyQtl = convertToQtl(Number(quantity) || 0, inputUnit);

  const handleCropChange = (newCropId: CropId) => {
    setCropId(newCropId);
    setVariety(CROP_CATALOG[newCropId].varieties[0] || '');
    setCustomVariety('');
  };

  const handlePlotSelect = (pid: string) => {
    setSelectedPlotId(pid);
    const chosen = plots.find((p) => p.plot_id === pid);
    if (chosen) {
      setBatchLocation(chosen.location);
      handleCropChange(chosen.current_crop_id);
    }
  };

  const handleRegisterHarvest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!profile) return;

    const selectedDate = new Date(harvestDate);
    const todayZero = new Date();
    todayZero.setHours(0, 0, 0, 0);
    const diffDays = Math.floor(
      (todayZero.getTime() - selectedDate.getTime()) / (1000 * 60 * 60 * 24)
    );

    if (diffDays > 2) {
      setDateError(
        'Freshness Rule: Harvest registration permits up to 2 days (48 hours) backdating for produce shelf-life integrity.'
      );
      return;
    }
    if (variety === 'other' && !customVariety.trim()) {
      setDateError('Please specify the custom variety name.');
      return;
    }
    setDateError('');

    try {
      setIsSubmitting(true);
      await registerHarvestBatch(
        profile.uid,
        profile.name,
        cropId,
        variety,
        canonicalQtyQtl,
        Number(floorPricePerQtl),
        harvestDate,
        batchLocation,
        selectedPlotId || null,
        Boolean(profile.is_demo || isDemoMode),
        {
          customVariety: variety === 'other' ? customVariety.trim() : null,
          inputUnit,
          initialStatus: 'DRAFT',
          demoOwnerUid: profile.demo_owner_uid ?? sessionUid,
        }
      );
      setShowModal(false);
      setQuantity(40);
      setInputUnit('qtl');
      setCustomVariety('');
      setFloorPricePerQtl(2100);
    } catch (err) {
      console.error('Failed to register batch:', err);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleGenerateTelegramLink = async () => {
    setTelegramLoading(true);
    setTelegramError(null);
    try {
      const res = await requestUserTelegramDeepLink();
      setTelegramLinkUrl(res.deep_link);
    } catch (err: any) {
      setTelegramError(err?.detail || err?.message || 'Could not generate Telegram link.');
    } finally {
      setTelegramLoading(false);
    }
  };

  return (
    <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-4 sm:py-8 space-y-5 sm:space-y-8">
      {/* Banner */}
      <div className="bg-gradient-to-r from-emerald-800 via-emerald-700 to-green-700 rounded-2xl sm:rounded-3xl p-5 sm:p-8 text-white shadow-xl shadow-emerald-900/10 flex flex-col md:flex-row items-start md:items-center justify-between gap-4 sm:gap-6">
        <div>
          <div className="flex items-center space-x-2 text-emerald-200 text-[11px] sm:text-xs font-semibold uppercase tracking-wider">
            <Sprout className="w-4 h-4 shrink-0" />
            <span>Farmer Operations Console (v3.0)</span>
          </div>
          <h1 className="text-xl sm:text-3xl font-extrabold mt-1 tracking-tight">
            Namaste, {profile?.name}
          </h1>
          <p className="text-emerald-100 text-xs sm:text-sm mt-1 max-w-xl">
            Manage 13 crops, track field plots, run CrewAI + Cold Storage simulations, and verify
            deals with isolated OTP secrets.
          </p>
        </div>

        <button
          onClick={() => {
            setBatchLocation(profile?.location || KARNATAKA_LOCATION_PRESETS.hubballi);
            setShowModal(true);
          }}
          className="w-full sm:w-auto px-5 py-3 bg-white text-emerald-800 hover:bg-emerald-50 font-bold text-sm rounded-2xl shadow-lg transition-all flex items-center justify-center space-x-2 shrink-0 group"
        >
          <Plus className="w-4 h-4 text-emerald-600 group-hover:rotate-90 transition-transform" />
          <span>Register Harvest Batch</span>
        </button>
      </div>

      {/* Active Deals */}
      {myDeals.length > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <div className="flex items-center space-x-2">
              <KeyRound className="w-5 h-5 text-amber-600" />
              <h2 className="text-base font-bold text-slate-900">
                Active Deals &amp; Isolated Verification PINs
              </h2>
            </div>
            <span className="text-xs text-slate-500 font-medium">Digital Handshake Protocol</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {myDeals.map((deal) => (
              <FarmerDealCard
                key={deal.deal_id}
                deal={deal}
                getUserDisplayName={getUserDisplayName}
              />
            ))}
          </div>
        </div>
      )}

      {/* Tab Navigation */}
      <div className="flex border-b border-slate-200 overflow-x-auto no-scrollbar -mx-3 px-3 sm:mx-0 sm:px-0">
        <button
          onClick={() => setActiveTab('batches')}
          className={`py-3 px-4 sm:px-5 text-xs sm:text-sm font-bold border-b-2 flex items-center space-x-1.5 sm:space-x-2 whitespace-nowrap transition-colors ${
            activeTab === 'batches'
              ? 'border-emerald-600 text-emerald-800'
              : 'border-transparent text-slate-500 hover:text-slate-800'
          }`}
        >
          <Sprout className="w-4 h-4" />
          <span>Batches</span>
          <span className="text-[10px] ml-1 px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">
            {myBatches.length}
          </span>
        </button>

        <button
          onClick={() => setActiveTab('inventory')}
          className={`py-3 px-4 sm:px-5 text-xs sm:text-sm font-bold border-b-2 flex items-center space-x-1.5 sm:space-x-2 whitespace-nowrap transition-colors ${
            activeTab === 'inventory'
              ? 'border-emerald-600 text-emerald-800'
              : 'border-transparent text-slate-500 hover:text-slate-800'
          }`}
        >
          <Boxes className="w-4 h-4" />
          <span>Farm Inventory</span>
        </button>

        <button
          onClick={() => setActiveTab('plots')}
          className={`py-3 px-4 sm:px-5 text-xs sm:text-sm font-bold border-b-2 flex items-center space-x-1.5 sm:space-x-2 whitespace-nowrap transition-colors ${
            activeTab === 'plots'
              ? 'border-emerald-600 text-emerald-800'
              : 'border-transparent text-slate-500 hover:text-slate-800'
          }`}
        >
          <Droplets className="w-4 h-4" />
          <span>Plots &amp; Alerts</span>
          <span className="text-[10px] ml-1 px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
            {plots.length}
          </span>
        </button>
      </div>

      {/* VIEW 1: ACTIVE BATCHES */}
      {activeTab === 'batches' && (
        <div className="space-y-4">
          {batchesLoading ? (
            <div className="p-12 text-center text-slate-400 text-sm">
              Loading harvest inventory...
            </div>
          ) : myBatches.length === 0 ? (
            <div className="bg-white rounded-3xl border border-dashed border-slate-300 p-12 text-center space-y-4">
              <Sprout className="w-10 h-10 text-emerald-600 mx-auto" />
              <h3 className="text-base font-bold text-slate-900">
                No Harvest Batches Registered Yet
              </h3>
              <button
                onClick={() => setShowModal(true)}
                className="px-4 py-2.5 bg-emerald-600 text-white rounded-xl text-xs font-semibold hover:bg-emerald-700"
              >
                Register First Batch
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {myBatches.map((batch) => (
                <FarmerBatchCard key={batch.batch_id} batch={batch} />
              ))}
            </div>
          )}
        </div>
      )}

      {/* VIEW 2: FARM STOCK INVENTORY */}
      {activeTab === 'inventory' && (
        <div className="space-y-6">
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 flex items-center justify-between gap-4">
            <div className="flex items-start space-x-3">
              <div className="w-10 h-10 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center">
                <Warehouse className="w-5 h-5" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-900">Farm Location &amp; GPS</h3>
                <p className="text-xs text-slate-600">{profile?.location?.formatted_address}</p>
                <div className="text-[11px] font-mono text-emerald-700 mt-1 flex items-center space-x-2">
                  <MapPin className="w-3 h-3" />
                  <span>
                    {profile?.location?.lat.toFixed(6)}° N, {profile?.location?.lng.toFixed(6)}° E
                  </span>
                </div>
              </div>
            </div>
          </div>

          {/* Mobile Inventory Cards */}
          <div className="md:hidden space-y-3">
            {myBatches.length === 0 ? (
              <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center text-xs text-slate-400">
                No batches in inventory yet.
              </div>
            ) : (
              myBatches.map((b) => (
                <FarmerBatchCard key={b.batch_id} batch={b} />
              ))
            )}
          </div>

          {/* Desktop Inventory Table */}
          <div className="hidden md:block bg-white rounded-2xl border border-slate-200 shadow-sm overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-600">
              <thead className="bg-slate-50 text-[11px] uppercase font-bold text-slate-400 border-b border-slate-100">
                <tr>
                  <th className="py-3 px-6">Crop &amp; Variety</th>
                  <th className="py-3 px-4">Volume</th>
                  <th className="py-3 px-4">Floor Price (Sealed)</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-6 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {myBatches.map((b) => (
                  <FarmerInventoryRow key={b.batch_id} batch={b} />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* VIEW 3: PLOTS CRUD & TELEGRAM IDENTITY BINDING */}
      {activeTab === 'plots' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Farmer-Friendly Server-Validated Plots & SHC Manager */}
          <div className="lg:col-span-2 bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
            <div className="border-b border-slate-100 pb-3">
              <h3 className="text-base font-bold text-slate-900">Registered Farm Plots</h3>
              <p className="text-xs text-slate-500">
                Server-validated irrigation logs, SHC nutrient profile, local land units, and 13-crop stages.
              </p>
            </div>
            {profile && (
              <PlotManagerPanel
                uid={profile.uid}
                plots={plots}
                loading={plotsLoading}
                defaultLocation={profile.location || KARNATAKA_LOCATION_PRESETS.hubballi}
                preferredLanguage={profile.preferred_language}
                isDemo={Boolean(profile.is_demo || isDemoMode)}
                demoOwnerUid={profile.demo_owner_uid ?? sessionUid}
              />
            )}
          </div>

          {/* Server-Bound Telegram Alert Setup */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
            <div className="flex items-center space-x-2 border-b border-slate-100 pb-3">
              <MessageCircle className="w-5 h-5 text-sky-600" />
              <h3 className="text-base font-bold text-slate-900">Telegram Voice Advisory</h3>
            </div>
            <p className="text-xs text-slate-600">
              Bind your Telegram account via single-use deep-link token. Identities are isolated
              server-side for alert dispatch only.
            </p>
            <div className="space-y-3">
              <button
                onClick={handleGenerateTelegramLink}
                disabled={telegramLoading}
                className="w-full py-2.5 px-4 bg-sky-600 hover:bg-sky-700 text-white rounded-xl text-xs font-bold"
              >
                {telegramLoading ? 'Generating Token...' : 'Generate 10-Min Telegram Deep Link'}
              </button>
              {telegramLinkUrl && (
                <a
                  href={telegramLinkUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="block p-3 rounded-xl bg-sky-50 border border-sky-200 text-xs text-sky-800 font-semibold break-all underline"
                >
                  Open Bot: {telegramLinkUrl}
                </a>
              )}
              {telegramError && <p className="text-[11px] text-amber-700">{telegramError}</p>}
            </div>
          </div>
        </div>
      )}

      {/* Register Harvest Modal (Bottom-sheet on mobile, centered card on desktop) */}
      {showModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4">
          <div className="bg-white rounded-t-3xl sm:rounded-3xl max-w-lg w-full p-5 sm:p-8 pb-safe space-y-5 shadow-2xl border border-slate-200 max-h-[92dvh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-base sm:text-lg font-extrabold text-slate-900">
                  Register New Harvest (13-Crop Catalog)
                </h3>
                <p className="text-xs text-slate-500">
                  Starts in DRAFT with floor reserve &amp; exact GPS sealed in private/terms.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowModal(false)}
                aria-label="Close harvest registration modal"
                className="w-9 h-9 rounded-full bg-slate-100 text-slate-500 hover:text-slate-700 font-bold flex items-center justify-center shrink-0"
              >
                ✕
              </button>
            </div>

            {dateError && (
              <div className="p-3 bg-red-50 border border-red-200 rounded-xl text-xs text-red-700 flex items-start space-x-2">
                <AlertTriangle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
                <span>{dateError}</span>
              </div>
            )}

            <form onSubmit={handleRegisterHarvest} className="space-y-4">
              {plots.length > 0 && (
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">
                    Link Farm Plot (Optional)
                  </label>
                  <select
                    value={selectedPlotId}
                    onChange={(e) => handlePlotSelect(e.target.value)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    <option value="">-- Standalone Batch --</option>
                    {plots.map((p) => (
                      <option key={p.plot_id} value={p.plot_id}>
                        {p.plot_name} ({CROP_CATALOG[p.current_crop_id]?.display_name})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">
                    Crop (Canonical 9-Crop Enum)
                  </label>
                  <select
                    value={cropId}
                    onChange={(e) => handleCropChange(e.target.value as CropId)}
                    className="w-full py-2.5 px-3 rounded-xl border border-slate-300 text-xs bg-white font-semibold"
                  >
                    {CROP_LIST.map((c) => (
                      <option key={c.crop_id} value={c.crop_id}>
                        {c.display_name} (σ={c.post_harvest.default_sigma}%)
                      </option>
                    ))}
                  </select>
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Variety</label>
                  <select
                    value={variety}
                    onChange={(e) => setVariety(e.target.value)}
                    className="w-full py-2.5 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    {CROP_CATALOG[cropId].varieties.map((v) => (
                      <option key={v} value={v}>
                        {v}
                      </option>
                    ))}
                    <option value="other">Other (Custom Variety)</option>
                  </select>
                </div>
              </div>

              {variety === 'other' && (
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Custom Variety Name</label>
                  <input
                    type="text"
                    value={customVariety}
                    onChange={(e) => setCustomVariety(e.target.value)}
                    placeholder="Enter local cultivar name"
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                  />
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Volume</label>
                  <input
                    type="number"
                    min="0.5"
                    step="0.5"
                    value={quantity}
                    onChange={(e) => setQuantity(Number(e.target.value))}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Input Unit</label>
                  <select
                    value={inputUnit}
                    onChange={(e) => setInputUnit(e.target.value as InputWeightUnit)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white font-semibold"
                  >
                    <option value="qtl">Quintal (qtl)</option>
                    <option value="kg">Kilogram (kg)</option>
                    <option value="ton">Metric Ton</option>
                    <option value="maund">Maund (40kg)</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Floor (₹/qtl)</label>
                  <input
                    type="number"
                    min="0"
                    step="50"
                    value={floorPricePerQtl}
                    onChange={(e) => setFloorPricePerQtl(Number(e.target.value))}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
              </div>
              {inputUnit !== 'qtl' && (
                <div className="text-[11px] text-emerald-700 font-semibold">
                  Canonical normalized volume: {canonicalQtyQtl} Quintals
                </div>
              )}

              <div className="space-y-1">
                <label className="text-xs font-bold text-slate-700">
                  Harvest Date (Max 2-day backdate)
                </label>
                <input
                  type="date"
                  min={minHarvestDate}
                  max={maxHarvestDate}
                  value={harvestDate}
                  onChange={(e) => {
                    setHarvestDate(e.target.value);
                    setDateError('');
                  }}
                  required
                  className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                />
              </div>

              <LocationPicker
                value={batchLocation}
                onChange={setBatchLocation}
                label="Batch Origin Farmgate Location"
                compact
              />

              <div className="pt-3 flex justify-end space-x-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setShowModal(false)}
                  className="px-4 py-2 text-xs font-semibold text-slate-600"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="px-5 py-2 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold rounded-xl"
                >
                  {isSubmitting ? 'Registering...' : 'Register Batch'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Mobile Bottom App Navigation Bar */}
      <nav
        aria-label="Farmer mobile navigation"
        className="md:hidden fixed bottom-0 inset-x-0 z-40 bg-white/95 backdrop-blur border-t border-slate-200 pb-safe shadow-lg"
      >
        <div className="grid grid-cols-4 h-16 px-2">
          <button
            type="button"
            onClick={() => setActiveTab('batches')}
            className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-bold ${
              activeTab === 'batches' ? 'text-emerald-700' : 'text-slate-500'
            }`}
          >
            <Sprout className="w-4 h-4" />
            <span>Batches</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('inventory')}
            className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-bold ${
              activeTab === 'inventory' ? 'text-emerald-700' : 'text-slate-500'
            }`}
          >
            <Boxes className="w-4 h-4" />
            <span>Inventory</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('plots')}
            className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-bold ${
              activeTab === 'plots' ? 'text-emerald-700' : 'text-slate-500'
            }`}
          >
            <Droplets className="w-4 h-4" />
            <span>Plots</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setBatchLocation(profile?.location || KARNATAKA_LOCATION_PRESETS.hubballi);
              setShowModal(true);
            }}
            className="flex flex-col items-center justify-center gap-0.5 text-[11px] font-bold text-slate-600"
          >
            <Plus className="w-4 h-4" />
            <span>New Lot</span>
          </button>
        </div>
      </nav>

      {/* Floating Ask KisaanSaathi Voice Trigger + Mobile-Safe Drawer */}
      <button
        type="button"
        data-testid="open-voice-drawer-btn"
        onClick={() => setShowVoiceDrawer(true)}
        className="fixed bottom-20 right-3.5 md:bottom-6 md:right-6 z-40 px-4 py-3 rounded-full bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-xl shadow-emerald-900/25 flex items-center space-x-2 transition transform hover:scale-105 active:scale-95"
      >
        <Mic className="w-4 h-4 shrink-0" />
        <span>Ask KisaanSaathi Voice</span>
      </button>

      <VoiceAdvisorDrawer
        isOpen={showVoiceDrawer}
        onClose={() => setShowVoiceDrawer(false)}
        defaultLanguage={profile?.preferred_language || 'en'}
        plots={plots}
        uid={profile?.uid || null}
      />
    </div>
  );
};
