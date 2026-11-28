import React, { useState } from 'react';
import { useAuth } from '../../context/AuthContext';
import {
  useBatches,
  useBids,
  useDeals,
  useDealSecret,
  useMarketplaceUsers,
} from '../../hooks/useRealtime';
import {
  CROP_CATALOG,
  CROP_LIST,
  KARNATAKA_LOCATION_PRESETS,
} from '../../data/cropCatalog';
import {
  placeBuyerBid,
  reviseBuyerBid,
  withdrawBuyerBid,
  verifyDealPin,
  confirmDealPayment,
  cancelDeal,
  submitDealReview,
  formatINR,
} from '../../services/firebase';
import { LocationPicker } from '../shared/LocationPicker';
import type { BuyerBid, DealAndReview, InventoryBatch, UnifiedLocation } from '../../types';
import {
  Store,
  Star,
  CheckCircle2,
  KeyRound,
  TrendingUp,
  Package,
  MapPin,
  Boxes,
  Lock,
  Pencil,
  XCircle,
} from 'lucide-react';

const WholesalerDealCard: React.FC<{
  deal: DealAndReview;
  getUserDisplayName: (uid?: string | null, fallback?: string) => string;
}> = ({ deal, getUserDisplayName }) => {
  const buyerSecret = useDealSecret(deal.deal_id, 'buyer');
  const [pinInput, setPinInput] = useState('');
  const [verifying, setVerifying] = useState(false);
  const [pinError, setPinError] = useState('');
  const [farmerRating, setFarmerRating] = useState(5);
  const [transporterRating, setTransporterRating] = useState(5);
  const [ratingBusy, setRatingBusy] = useState(false);
  const [ratingError, setRatingError] = useState('');
  const [actionBusy, setActionBusy] = useState(false);

  const isTerminalOrInactive =
    deal.status === 'FULFILLED' ||
    deal.status === 'CANCELLED' ||
    deal.status === 'DISPUTED' ||
    deal.status === 'EXPIRED';

  const handleVerifyExFarmPickup = async () => {
    if (!pinInput || pinInput.length < 4) {
      setPinError('Enter Farmer’s 4-digit Farmgate PIN');
      return;
    }
    setVerifying(true);
    setPinError('');
    const res = await verifyDealPin(deal.deal_id, 'farmgate', pinInput);
    setVerifying(false);
    if (!res.ok) {
      setPinError(res.error || 'Incorrect Farmgate PIN');
    } else {
      setPinInput('');
    }
  };

  const handleRateFarmer = async () => {
    try {
      setRatingBusy(true);
      setRatingError('');
      await submitDealReview(deal.deal_id, 'farmer', farmerRating, deal.farmer_id, 'wholesaler');
    } catch (e: any) {
      setRatingError(e?.detail || e?.message || 'Rating failed.');
    } finally {
      setRatingBusy(false);
    }
  };

  const handleRateTransporter = async () => {
    if (!deal.transporter_id) return;
    try {
      setRatingBusy(true);
      setRatingError('');
      await submitDealReview(
        deal.deal_id,
        'transporter',
        transporterRating,
        deal.transporter_id,
        'wholesaler'
      );
    } catch (e: any) {
      setRatingError(e?.detail || e?.message || 'Rating failed.');
    } finally {
      setRatingBusy(false);
    }
  };

  const handleDisputePayment = async () => {
    try {
      setActionBusy(true);
      setRatingError('');
      await confirmDealPayment(deal.deal_id, 'DISPUTED');
    } catch (e: any) {
      setRatingError(e?.detail || e?.message || 'Dispute update failed.');
    } finally {
      setActionBusy(false);
    }
  };

  const handleCancelDeal = async () => {
    const reason = window.prompt(
      'Reason for cancelling this matched deal:',
      'Buyer requested cancellation'
    );
    if (!reason) return;
    try {
      setActionBusy(true);
      setRatingError('');
      await cancelDeal(deal.deal_id, reason);
    } catch (e: any) {
      setRatingError(e?.detail || e?.message || 'Could not cancel deal.');
    } finally {
      setActionBusy(false);
    }
  };

  const farmerReviewed = deal.ratings?.buyer_to_farmer != null;
  const transporterReviewed = deal.ratings?.buyer_to_transporter != null;
  const cropName = deal.crop_id
    ? CROP_CATALOG[deal.crop_id]?.display_name || deal.crop_id
    : 'Produce Lot';

  return (
    <div
      className={`p-5 rounded-2xl border ${
        deal.status === 'FULFILLED'
          ? 'border-purple-200 bg-purple-50/20'
          : deal.status === 'DISPUTED' || deal.status === 'CANCELLED'
          ? 'border-red-200 bg-red-50/20'
          : 'border-blue-200 bg-blue-50/20'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <span className="text-sm font-bold text-slate-900">
            {cropName} {deal.quantity_qtl ? `(${deal.quantity_qtl} qtl)` : ''} • {deal.delivery_term}
          </span>
          <div className="text-xs text-slate-500 mt-0.5">
            Farmer:{' '}
            <span className="font-semibold text-slate-800">
              {getUserDisplayName(deal.farmer_id, 'Farmer')}
            </span>
            {deal.delivery_term === 'FOR_MANDI' && deal.transporter_id && (
              <>
                {' '}
                • Transporter: {getUserDisplayName(deal.transporter_id, 'Carrier')}
              </>
            )}
          </div>
        </div>
        <div className="flex flex-col items-end gap-1">
          <span
            className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
              deal.status === 'FULFILLED'
                ? 'bg-purple-100 text-purple-800'
                : deal.status === 'DISPUTED' || deal.status === 'CANCELLED'
                ? 'bg-red-100 text-red-800'
                : 'bg-blue-100 text-blue-800'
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

      <div className="mt-3 p-3 bg-white rounded-xl border border-slate-200 text-xs flex justify-between items-center">
        <span>Agreed Price per Quintal:</span>
        <span className="text-base font-black text-emerald-700">
          {formatINR(deal.agreed_price_per_qtl)}/qtl
        </span>
      </div>

      {deal.exact_pickup_location && (
        <div className="mt-2 text-[11px] text-slate-600 flex items-center gap-1">
          <MapPin className="w-3 h-3 text-emerald-600 shrink-0" />
          <span>
            Unlocked Pickup GPS: {deal.exact_pickup_location.village},{' '}
            {deal.exact_pickup_location.district} ({deal.exact_pickup_location.lat.toFixed(4)}° N,{' '}
            {deal.exact_pickup_location.lng.toFixed(4)}° E)
          </span>
        </div>
      )}

      {/* Role-Enforced PIN Protocol per Spec §3.4 */}
      {!isTerminalOrInactive && (
        <div className="mt-4 pt-3 border-t border-slate-200/60 space-y-2">
          {deal.delivery_term === 'FOR_MANDI' ? (
            <div className="p-3 bg-white rounded-xl border border-slate-200">
              <span className="text-[10px] uppercase font-bold text-slate-500 block">
                Your Weighbridge Scale OTP (Give to Transporter Upon Arrival)
              </span>
              <div className="text-lg font-mono font-extrabold text-blue-900 tracking-widest mt-0.5">
                {buyerSecret?.scale_otp || '••••'}
              </div>
              <p className="text-[10px] text-slate-500 mt-1">
                Isolated secret: Transporter enters this code at mandi weighbridge after farmgate
                pickup is verified.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              <span className="text-xs font-bold text-slate-700 block">
                EX_FARM Pickup: Enter Farmer&apos;s Farmgate PIN
              </span>
              <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                <input
                  type="text"
                  maxLength={4}
                  placeholder="4-digit PIN"
                  value={pinInput}
                  onChange={(e) => setPinInput(e.target.value)}
                  className="w-full sm:w-32 py-2 px-3 text-center tracking-widest font-mono font-bold text-sm border border-slate-300 rounded-xl"
                />
                <button
                  onClick={handleVerifyExFarmPickup}
                  disabled={verifying}
                  className="w-full sm:w-auto px-4 py-2.5 sm:py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-bold"
                >
                  {verifying ? 'Verifying...' : 'Confirm Farmgate Pickup'}
                </button>
              </div>
              {pinError && <div className="text-[11px] text-red-600 font-semibold">{pinError}</div>}
            </div>
          )}
        </div>
      )}

      {deal.status === 'MATCHED' && (
        <div className="mt-3 pt-2 border-t border-slate-200/60 flex justify-end">
          <button
            type="button"
            disabled={actionBusy}
            onClick={handleCancelDeal}
            className="px-3 py-1 bg-slate-100 hover:bg-red-50 hover:text-red-700 text-slate-700 rounded-lg text-[11px] font-semibold border border-slate-200"
          >
            Cancel Deal
          </button>
        </div>
      )}

      {deal.status === 'FULFILLED' &&
        (deal.payment_status === 'PENDING' || !deal.payment_status) && (
          <div className="mt-3 pt-3 border-t border-slate-200/60 flex justify-between items-center gap-2">
            <span className="text-[11px] text-slate-500">
              Awaiting farmer settlement confirmation
            </span>
            <button
              type="button"
              disabled={actionBusy}
              onClick={handleDisputePayment}
              className="py-1.5 px-3 bg-red-50 hover:bg-red-100 text-red-700 border border-red-200 rounded-lg text-[11px] font-bold"
            >
              Dispute Settlement
            </button>
          </div>
        )}

      {/* Dual Reviews on FULFILLED (Farmer + Transporter on FOR_MANDI) */}
      {deal.status === 'FULFILLED' &&
        (!farmerReviewed ||
          (deal.delivery_term === 'FOR_MANDI' && deal.transporter_id && !transporterReviewed)) && (
          <div className="mt-4 pt-3 border-t border-purple-200 space-y-3">
            {!farmerReviewed && (
              <div className="space-y-1.5">
                <div className="text-xs font-bold text-purple-900">
                  Rate Farmer&apos;s Produce Quality
                </div>
                <div className="flex items-center justify-between">
                  <div className="flex items-center space-x-1">
                    {[1, 2, 3, 4, 5].map((star) => (
                      <button
                        key={star}
                        type="button"
                        onClick={() => setFarmerRating(star)}
                        className="p-0.5"
                      >
                        <Star
                          className={`w-4 h-4 ${
                            farmerRating >= star ? 'text-amber-500 fill-amber-400' : 'text-slate-300'
                          }`}
                        />
                      </button>
                    ))}
                  </div>
                  <button
                    onClick={handleRateFarmer}
                    disabled={ratingBusy}
                    className="px-3 py-1.5 bg-purple-700 hover:bg-purple-800 text-white rounded-lg text-xs font-bold"
                  >
                    Rate Farmer
                  </button>
                </div>
              </div>
            )}

            {deal.delivery_term === 'FOR_MANDI' &&
              deal.transporter_id &&
              !transporterReviewed && (
                <div className="space-y-1.5">
                  <div className="text-xs font-bold text-amber-900">
                    Rate Transporter Punctuality &amp; Handling
                  </div>
                  <div className="flex items-center justify-between">
                    <div className="flex items-center space-x-1">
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
                      onClick={handleRateTransporter}
                      disabled={ratingBusy}
                      className="px-3 py-1.5 bg-amber-600 hover:bg-amber-700 text-white rounded-lg text-xs font-bold"
                    >
                      Rate Transporter
                    </button>
                  </div>
                </div>
              )}
          </div>
        )}

      {ratingError && <p className="mt-2 text-[11px] text-red-600">{ratingError}</p>}

      {(farmerReviewed || transporterReviewed) && (
        <div className="mt-3 space-y-1 text-xs text-emerald-700 font-semibold">
          {farmerReviewed && (
            <div className="flex items-center">
              <CheckCircle2 className="w-3.5 h-3.5 mr-1" /> Farmer review submitted (
              {deal.ratings.buyer_to_farmer}★).
            </div>
          )}
          {transporterReviewed && (
            <div className="flex items-center">
              <CheckCircle2 className="w-3.5 h-3.5 mr-1" /> Transporter review submitted (
              {deal.ratings.buyer_to_transporter}★).
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export const WholesalerDashboard: React.FC = () => {
  const { profile, sessionUid, isDemoMode } = useAuth();
  const { batches, loading: batchesLoading } = useBatches();
  const { bids } = useBids(undefined, 'buyer');
  const { deals } = useDeals('wholesaler');

  const partyUids = deals.flatMap((d) => [d.farmer_id, d.transporter_id]);
  const { getUserDisplayName } = useMarketplaceUsers(partyUids);

  const [wholesalerTab, setWholesalerTab] = useState<'exchange' | 'farmer_stock'>('exchange');
  const [selectedCrop, setSelectedCrop] = useState<string>('ALL');
  const [biddingBatch, setBiddingBatch] = useState<InventoryBatch | null>(null);
  const [editingBid, setEditingBid] = useState<BuyerBid | null>(null);
  const [offeredPrice, setOfferedPrice] = useState<number>(2200);
  const [deliveryTerm, setDeliveryTerm] = useState<'EX_FARM' | 'FOR_MANDI'>('EX_FARM');
  const [deliveryLocation, setDeliveryLocation] = useState<UnifiedLocation>(
    profile?.location || KARNATAKA_LOCATION_PRESETS.belagavi
  );
  const [submittingBid, setSubmittingBid] = useState(false);
  const [bidActionErr, setBidActionErr] = useState<string | null>(null);

  const activeBatches = batches.filter((b) => {
    if (b.status !== 'LISTED_ACTIVE') return false;
    if (selectedCrop === 'ALL') return true;
    return b.crop_id === selectedCrop;
  });

  const myBids = bids.filter((b) => b.buyer_id === profile?.uid);
  const myDeals = deals.filter((d) => d.buyer_id === profile?.uid);

  const handlePlaceOrReviseBid = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!profile) return;
    setBidActionErr(null);

    try {
      setSubmittingBid(true);
      if (editingBid) {
        await reviseBuyerBid(
          editingBid.bid_id,
          Number(offeredPrice),
          editingBid.bid_revision ?? 0,
          deliveryTerm,
          deliveryTerm === 'FOR_MANDI' ? deliveryLocation : null
        );
        setEditingBid(null);
      } else if (biddingBatch) {
        await placeBuyerBid(
          biddingBatch.batch_id,
          biddingBatch.farmer_id,
          profile.uid,
          profile.trust_score,
          profile.user_status,
          Number(offeredPrice),
          deliveryTerm,
          deliveryTerm === 'FOR_MANDI' ? deliveryLocation : null,
          Boolean(profile.is_demo || isDemoMode),
          profile.demo_owner_uid ?? sessionUid
        );
        setBiddingBatch(null);
      }
    } catch (err: any) {
      setBidActionErr(err?.detail || err?.message || 'Failed to submit bid.');
    } finally {
      setSubmittingBid(false);
    }
  };

  const handleWithdrawBid = async (bidId: string) => {
    if (!window.confirm('Withdraw this open bid?')) return;
    try {
      await withdrawBuyerBid(bidId);
    } catch (err: any) {
      setBidActionErr(err?.message || 'Could not withdraw bid.');
    }
  };

  return (
    <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-4 sm:py-8 space-y-5 sm:space-y-8">
      {/* Banner */}
      <div className="bg-gradient-to-r from-blue-900 via-blue-800 to-indigo-800 rounded-2xl sm:rounded-3xl p-5 sm:p-8 text-white shadow-xl shadow-blue-900/15 flex flex-col md:flex-row items-start md:items-center justify-between gap-4 sm:gap-6">
        <div>
          <div className="flex items-center space-x-2 text-blue-200 text-[11px] sm:text-xs font-semibold uppercase tracking-wider">
            <Store className="w-4 h-4 shrink-0" />
            <span>Wholesaler &amp; Buyer Exchange (v3.0 Sealed Bidding)</span>
          </div>
          <h1 className="text-xl sm:text-3xl font-extrabold mt-1 tracking-tight">
            {profile?.name}
          </h1>
          <p className="text-blue-100 text-xs sm:text-sm mt-1 max-w-xl">
            Place EX_FARM or FOR_MANDI sealed offers across all 13 canonical crops, share Scale OTPs
            securely, and build your Bayesian trust rating.
          </p>
        </div>

        <div className="w-full md:w-auto bg-white/10 backdrop-blur rounded-2xl border border-white/20 p-3.5 sm:p-4 text-xs space-y-1.5 sm:space-y-2 shrink-0">
          <div className="flex items-center justify-between space-x-4">
            <span className="text-blue-200">Bayesian Trust:</span>
            <div className="flex items-center font-bold text-amber-300">
              <Star className="w-4 h-4 fill-amber-300 mr-1" />
              {profile?.trust_score.toFixed(2)} / 5.0
            </div>
          </div>
          <div className="flex items-center justify-between space-x-4">
            <span className="text-blue-200">Completed Deals:</span>
            <span className="font-bold text-white">{profile?.completed_deals_count}</span>
          </div>
          <div className="flex items-center justify-between space-x-4">
            <span className="text-blue-200">Standing:</span>
            <span className="font-bold text-emerald-300 uppercase">{profile?.user_status}</span>
          </div>
        </div>
      </div>

      {/* Active Contracts */}
      {myDeals.length > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <div className="flex items-center space-x-2">
              <KeyRound className="w-5 h-5 text-blue-600" />
              <h2 className="text-base font-bold text-slate-900">
                Your Active Contracts &amp; Custody Verification
              </h2>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {myDeals.map((deal) => (
              <WholesalerDealCard
                key={deal.deal_id}
                deal={deal}
                getUserDisplayName={getUserDisplayName}
              />
            ))}
          </div>
        </div>
      )}

      {/* Tabs */}
      <div className="flex border-b border-slate-200 overflow-x-auto no-scrollbar">
        <button
          onClick={() => setWholesalerTab('exchange')}
          className={`py-3 px-4 sm:px-5 text-xs sm:text-sm font-bold border-b-2 flex items-center space-x-2 whitespace-nowrap ${
            wholesalerTab === 'exchange'
              ? 'border-blue-600 text-blue-800'
              : 'border-transparent text-slate-500'
          }`}
        >
          <Store className="w-4 h-4 shrink-0" />
          <span>Active Marketplace ({activeBatches.length})</span>
        </button>
        <button
          onClick={() => setWholesalerTab('farmer_stock')}
          className={`py-3 px-4 sm:px-5 text-xs sm:text-sm font-bold border-b-2 flex items-center space-x-2 whitespace-nowrap ${
            wholesalerTab === 'farmer_stock'
              ? 'border-blue-600 text-blue-800'
              : 'border-transparent text-slate-500'
          }`}
        >
          <Boxes className="w-4 h-4 shrink-0" />
          <span>All Visible Lots ({batches.length})</span>
        </button>
      </div>

      {wholesalerTab === 'exchange' && (
        <div className="space-y-4">
          <div className="flex overflow-x-auto no-scrollbar sm:flex-wrap items-center gap-1.5 bg-slate-100 p-1.5 rounded-xl text-xs font-semibold">
            <button
              onClick={() => setSelectedCrop('ALL')}
              className={`px-3 py-1.5 rounded-lg shrink-0 ${
                selectedCrop === 'ALL' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              ALL
            </button>
            {CROP_LIST.map((c) => (
              <button
                key={c.crop_id}
                onClick={() => setSelectedCrop(c.crop_id)}
                className={`px-3 py-1.5 rounded-lg shrink-0 ${
                  selectedCrop === c.crop_id
                    ? 'bg-white text-slate-900 shadow-sm'
                    : 'text-slate-500'
                }`}
              >
                {c.display_name}
              </button>
            ))}
          </div>

          {batchesLoading ? (
            <div className="p-12 text-center text-slate-400 text-sm">
              Loading live marketplace...
            </div>
          ) : activeBatches.length === 0 ? (
            <div className="bg-white rounded-3xl border border-dashed border-slate-300 p-12 text-center space-y-2">
              <Package className="w-10 h-10 text-slate-300 mx-auto" />
              <div className="text-sm font-bold text-slate-700">No Active Batches Found</div>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {activeBatches.map((batch) => {
                const cropName = CROP_CATALOG[batch.crop_id]?.display_name || batch.crop_id;
                const varietyLabel =
                  batch.variety === 'other' && batch.custom_variety
                    ? batch.custom_variety
                    : batch.variety;
                return (
                  <div
                    key={batch.batch_id}
                    className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 flex flex-col justify-between"
                  >
                    <div className="space-y-3">
                      <div className="flex items-start justify-between">
                        <div>
                          <span className="text-xs font-bold text-blue-800 bg-blue-50 px-2.5 py-0.5 rounded-full border border-blue-200">
                            {cropName}
                          </span>
                          <h3 className="text-base font-extrabold text-slate-900 mt-1">
                            {varietyLabel}
                          </h3>
                        </div>
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
                          LIVE
                        </span>
                      </div>

                      <div className="space-y-1.5 text-xs text-slate-600 pt-2 border-t border-slate-100">
                        <div className="flex justify-between">
                          <span className="text-slate-400">Volume:</span>
                          <span className="font-bold text-slate-900">
                            {batch.quantity_qtl} Quintals
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-slate-400">Harvest Date:</span>
                          <span className="font-semibold text-slate-700">{batch.harvest_date}</span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-slate-400">Floor Reserve:</span>
                          <span className="font-semibold text-slate-500 flex items-center gap-1">
                            <Lock className="w-3 h-3 text-slate-400" />
                            <span>Sealed (Blind Auction)</span>
                          </span>
                        </div>
                        <div className="pt-1 text-[11px] text-slate-500 flex items-center">
                          <MapPin className="w-3 h-3 text-slate-400 mr-1 shrink-0" />
                          <span>
                            {batch.location.village}, {batch.location.district} (approx.{' '}
                            {batch.location.lat.toFixed(2)}° N)
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="pt-4 mt-4 border-t border-slate-100">
                      <button
                        onClick={() => {
                          setEditingBid(null);
                          setBidActionErr(null);
                          setBiddingBatch(batch);
                          setOfferedPrice(2500);
                          setDeliveryTerm('EX_FARM');
                          setDeliveryLocation(
                            profile?.location || KARNATAKA_LOCATION_PRESETS.belagavi
                          );
                        }}
                        className="w-full py-2.5 px-4 bg-blue-600 hover:bg-blue-700 text-white font-semibold text-xs rounded-xl flex items-center justify-center space-x-2"
                      >
                        <span>Place Sealed Bid</span>
                        <TrendingUp className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {wholesalerTab === 'farmer_stock' && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
          {batches.map((batch) => {
            const cropName = CROP_CATALOG[batch.crop_id]?.display_name || batch.crop_id;
            const varietyLabel =
              batch.variety === 'other' && batch.custom_variety
                ? batch.custom_variety
                : batch.variety;
            return (
              <div
                key={batch.batch_id}
                className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 space-y-3 text-xs"
              >
                <div className="flex justify-between items-start">
                  <div>
                    <span className="font-bold text-emerald-800">{cropName}</span>
                    <div className="text-sm font-extrabold text-slate-900">{varietyLabel}</div>
                  </div>
                  <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100">
                    {batch.status}
                  </span>
                </div>
                <div>
                  {batch.quantity_qtl} qtl • {batch.lot_policy || 'WHOLE_LOT'}
                </div>
                <div className="text-slate-500">
                  {batch.location.village}, {batch.location.district}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* My Bids */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
        <div className="flex items-center justify-between border-b border-slate-100 pb-3">
          <h3 className="text-sm font-bold text-slate-900">
            My Submitted Sealed Bids ({myBids.length})
          </h3>
        </div>
        {myBids.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-400">No bids placed yet.</div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {myBids.map((bid) => {
              const revCount = bid.bid_revision ?? 0;
              return (
                <div
                  key={bid.bid_id}
                  className="p-4 rounded-xl border border-slate-200 bg-slate-50/50 text-xs space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-extrabold text-slate-900">
                      {formatINR(bid.offered_price_per_qtl)} / qtl
                    </span>
                    <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-200">
                      {bid.status}
                    </span>
                  </div>
                  <div className="text-slate-500 flex items-center justify-between">
                    <span>{bid.delivery_term}</span>
                    <span className="text-[11px] font-semibold">Revisions: {revCount}/3</span>
                  </div>
                  {bid.delivery_location && (
                    <div className="text-[11px] text-slate-500">
                      To: {bid.delivery_location.village}, {bid.delivery_location.district}
                    </div>
                  )}
                  {bid.status === 'OPEN' && (
                    <div className="pt-2 border-t border-slate-200 flex items-center gap-2">
                      {revCount < 3 && (
                        <button
                          type="button"
                          onClick={() => {
                            setBiddingBatch(null);
                            setBidActionErr(null);
                            setEditingBid(bid);
                            setOfferedPrice(bid.offered_price_per_qtl);
                            setDeliveryTerm(bid.delivery_term);
                            setDeliveryLocation(
                              bid.delivery_location ||
                                profile?.location ||
                                KARNATAKA_LOCATION_PRESETS.belagavi
                            );
                          }}
                          className="flex-1 py-1.5 px-2.5 bg-white hover:bg-blue-50 text-blue-700 border border-blue-200 rounded-lg text-[11px] font-bold flex items-center justify-center gap-1"
                        >
                          <Pencil className="w-3 h-3" />
                          <span>Revise Bid</span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => handleWithdrawBid(bid.bid_id)}
                        className="py-1.5 px-2.5 bg-white hover:bg-red-50 text-red-700 border border-red-200 rounded-lg text-[11px] font-bold flex items-center gap-1"
                      >
                        <XCircle className="w-3 h-3" />
                        <span>Withdraw</span>
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Place or Revise Bid Modal */}
      {(biddingBatch || editingBid) && (
        <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4">
          <div className="bg-white rounded-t-3xl sm:rounded-3xl max-w-lg w-full p-5 sm:p-8 pb-safe space-y-5 shadow-2xl border border-slate-200 max-h-[92dvh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-lg font-bold text-slate-900">
                  {editingBid
                    ? `Revise Bid (Revision ${(editingBid.bid_revision ?? 0) + 1} of 3)`
                    : 'Submit Sealed Buyer Bid'}
                </h3>
                {biddingBatch && (
                  <p className="text-xs text-slate-500">
                    {CROP_CATALOG[biddingBatch.crop_id]?.display_name || biddingBatch.crop_id} •{' '}
                    {biddingBatch.variety === 'other' && biddingBatch.custom_variety
                      ? biddingBatch.custom_variety
                      : biddingBatch.variety}{' '}
                    ({biddingBatch.quantity_qtl} qtl)
                  </p>
                )}
              </div>
              <button
                onClick={() => {
                  setBiddingBatch(null);
                  setEditingBid(null);
                }}
                className="text-slate-400 hover:text-slate-600 font-bold"
              >
                ✕
              </button>
            </div>

            <div className="p-2.5 bg-blue-50 border border-blue-200 rounded-xl text-[11px] text-blue-900 flex items-start space-x-1.5">
              <Lock className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
              <span>
                Sealed Blind Bid: Competitor offers and the farmer&apos;s private reserve floor are
                isolated server-side. Only your offer competes.
              </span>
            </div>

            {bidActionErr && (
              <div className="p-2.5 bg-red-50 border border-red-200 rounded-xl text-[11px] text-red-700 font-semibold">
                {bidActionErr}
              </div>
            )}

            <form onSubmit={handlePlaceOrReviseBid} className="space-y-4">
              <div className="space-y-1">
                <label className="text-xs font-bold text-slate-700">
                  Offered Price (₹ / Quintal)
                </label>
                <input
                  type="number"
                  min="100"
                  step="50"
                  value={offeredPrice}
                  onChange={(e) => setOfferedPrice(Number(e.target.value))}
                  required
                  className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm font-bold"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <button
                  type="button"
                  onClick={() => setDeliveryTerm('EX_FARM')}
                  className={`p-3 rounded-xl border text-xs font-semibold ${
                    deliveryTerm === 'EX_FARM'
                      ? 'border-blue-600 bg-blue-50 text-blue-900'
                      : 'border-slate-200 text-slate-600'
                  }`}
                >
                  <div>Ex-Farm Pickup</div>
                  <div className="text-[10px] font-normal">Buyer handles transport</div>
                </button>
                <button
                  type="button"
                  onClick={() => setDeliveryTerm('FOR_MANDI')}
                  className={`p-3 rounded-xl border text-xs font-semibold ${
                    deliveryTerm === 'FOR_MANDI'
                      ? 'border-blue-600 bg-blue-50 text-blue-900'
                      : 'border-slate-200 text-slate-600'
                  }`}
                >
                  <div>FOR Mandi</div>
                  <div className="text-[10px] font-normal">Delivered to destination</div>
                </button>
              </div>

              {deliveryTerm === 'FOR_MANDI' && (
                <LocationPicker
                  value={deliveryLocation}
                  onChange={setDeliveryLocation}
                  label="Mandatory Delivery Destination (FOR_MANDI)"
                  compact
                />
              )}

              <div className="pt-3 flex justify-end space-x-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => {
                    setBiddingBatch(null);
                    setEditingBid(null);
                  }}
                  className="px-4 py-2 text-xs font-semibold text-slate-600"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submittingBid}
                  className="px-5 py-2 bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold rounded-xl"
                >
                  {submittingBid
                    ? 'Saving...'
                    : editingBid
                    ? 'Update Sealed Bid'
                    : 'Submit Sealed Bid'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
