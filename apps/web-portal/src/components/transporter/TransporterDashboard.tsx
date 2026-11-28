import React, { useState } from 'react';
import { useAuth } from '../../context/AuthContext';
import { useRoutes, useDeals, useMarketplaceUsers } from '../../hooks/useRealtime';
import { CROP_CATALOG, KARNATAKA_LOCATION_PRESETS } from '../../data/cropCatalog';
import { computeEstimatedTrip1Price } from '../../services/demoFallbackMath';
import {
  declareTransporterRoute,
  verifyDealPin,
  formatINR,
  toDateMs,
} from '../../services/firebase';
import { LocationPicker } from '../shared/LocationPicker';
import type { DealAndReview, UnifiedLocation } from '../../types';
import { Truck, Plus, Star, CheckCircle2, KeyRound, MapPin, Clock } from 'lucide-react';

const TransporterDealCard: React.FC<{
  deal: DealAndReview;
  getUserDisplayName: (uid?: string | null, fallback?: string) => string;
}> = ({ deal, getUserDisplayName }) => {
  const [pinInput, setPinInput] = useState('');
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState('');

  const farmgateVerified =
    deal.verification_status?.farmgate_verified ??
    deal.verification_pins?.farmgate_verified ??
    false;
  const scaleVerified =
    deal.verification_status?.scale_verified ??
    deal.verification_pins?.scale_verified ??
    false;
  const cropName = deal.crop_id
    ? CROP_CATALOG[deal.crop_id]?.display_name || deal.crop_id
    : 'Produce Lot';

  const handleVerify = async (stage: 'farmgate' | 'scale') => {
    if (!pinInput || pinInput.length < 4) {
      setError('Enter 4-digit PIN');
      return;
    }
    setVerifying(true);
    setError('');
    const res = await verifyDealPin(deal.deal_id, stage, pinInput);
    setVerifying(false);
    if (res.ok) {
      setPinInput('');
    } else {
      setError(res.error || 'PIN verification failed.');
    }
  };

  return (
    <div
      className={`p-5 rounded-2xl border ${
        deal.status === 'FULFILLED'
          ? 'border-purple-200 bg-purple-50/20'
          : deal.status === 'DISPUTED' || deal.status === 'CANCELLED'
          ? 'border-red-200 bg-red-50/20'
          : 'border-amber-200 bg-amber-50/20'
      }`}
    >
      <div className="flex items-start justify-between">
        <div>
          <span className="text-sm font-bold text-slate-900">
            {cropName} {deal.quantity_qtl ? `(${deal.quantity_qtl} qtl)` : ''}
          </span>
          <div className="text-xs text-slate-500 mt-0.5">
            Farmer:{' '}
            <span className="font-semibold text-slate-800">
              {getUserDisplayName(deal.farmer_id, 'Farmer')}
            </span>{' '}
            • Buyer:{' '}
            <span className="font-semibold text-slate-800">
              {getUserDisplayName(deal.buyer_id, 'Buyer')}
            </span>
          </div>
        </div>
        <span
          className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
            deal.status === 'FULFILLED'
              ? 'bg-purple-100 text-purple-800'
              : deal.status === 'DISPUTED' || deal.status === 'CANCELLED'
              ? 'bg-red-100 text-red-800'
              : 'bg-amber-100 text-amber-800'
          }`}
        >
          {deal.status}
        </span>
      </div>

      {deal.exact_pickup_location && (
        <div className="mt-2 text-[11px] text-slate-600 flex items-center gap-1">
          <MapPin className="w-3 h-3 text-emerald-600 shrink-0" />
          <span>
            Unlocked Farmgate GPS: {deal.exact_pickup_location.village},{' '}
            {deal.exact_pickup_location.district} ({deal.exact_pickup_location.lat.toFixed(4)}° N,{' '}
            {deal.exact_pickup_location.lng.toFixed(4)}° E)
          </span>
        </div>
      )}

      {/* Dual-Stage Custody Flow for Transporter on FOR_MANDI */}
      {deal.status === 'DISPUTED' || deal.status === 'CANCELLED' || deal.status === 'EXPIRED' ? (
        <div className="mt-4 pt-3 border-t border-slate-200/60 text-xs text-red-700 font-semibold">
          Deal is {deal.status}. Verification closed.
        </div>
      ) : !farmgateVerified ? (
        <div className="mt-4 pt-3 border-t border-slate-200/60 space-y-2">
          <span className="text-xs font-bold text-slate-700 block">
            Stage 1: Confirm Farmgate Cargo Pickup (Enter Farmer&apos;s PIN)
          </span>
          <div className="flex flex-col sm:flex-row sm:items-center gap-2">
            <input
              type="text"
              maxLength={4}
              placeholder="Farmer PIN"
              value={pinInput}
              onChange={(e) => setPinInput(e.target.value)}
              className="w-full sm:w-32 py-2 px-3 text-center tracking-widest font-mono font-bold text-sm border border-slate-300 rounded-xl"
            />
            <button
              onClick={() => handleVerify('farmgate')}
              disabled={verifying}
              className="w-full sm:w-auto px-4 py-2.5 sm:py-2 bg-amber-600 hover:bg-amber-700 text-white rounded-xl text-xs font-bold"
            >
              {verifying ? 'Verifying...' : 'Confirm Pickup'}
            </button>
          </div>
          {error && <div className="text-[11px] text-red-600 font-semibold">{error}</div>}
        </div>
      ) : !scaleVerified ? (
        <div className="mt-4 pt-3 border-t border-slate-200/60 space-y-2">
          <div className="text-xs text-emerald-700 font-semibold flex items-center">
            <CheckCircle2 className="w-4 h-4 mr-1 text-emerald-600" /> Stage 1 Farmgate Verified — In
            Transit
          </div>
          <span className="text-xs font-bold text-slate-700 block">
            Stage 2: Confirm Mandi Weighbridge Arrival (Enter Buyer&apos;s Scale PIN)
          </span>
          <div className="flex flex-col sm:flex-row sm:items-center gap-2">
            <input
              type="text"
              maxLength={4}
              placeholder="Buyer PIN"
              value={pinInput}
              onChange={(e) => setPinInput(e.target.value)}
              className="w-full sm:w-32 py-2 px-3 text-center tracking-widest font-mono font-bold text-sm border border-slate-300 rounded-xl"
            />
            <button
              onClick={() => handleVerify('scale')}
              disabled={verifying}
              className="w-full sm:w-auto px-4 py-2.5 sm:py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-bold"
            >
              {verifying ? 'Verifying...' : 'Complete Delivery'}
            </button>
          </div>
          {error && <div className="text-[11px] text-red-600 font-semibold">{error}</div>}
        </div>
      ) : (
        <div className="mt-4 pt-3 border-t border-slate-200/60 text-xs text-emerald-700 font-semibold flex items-center">
          <CheckCircle2 className="w-4 h-4 mr-1 text-emerald-600" />
          Both Farmgate &amp; Weighbridge Scale Verified — Delivery Fulfilled!
        </div>
      )}
    </div>
  );
};

export const TransporterDashboard: React.FC = () => {
  const { profile, sessionUid, isDemoMode } = useAuth();
  const { routes, loading: routesLoading } = useRoutes();
  const { deals } = useDeals('transporter');

  const partyUids = [
    profile?.uid,
    ...deals.flatMap((d) => [d.farmer_id, d.buyer_id]),
    ...routes.map((r) => r.transporter_id),
  ];
  const { usersMap, getUserDisplayName } = useMarketplaceUsers(partyUids);

  const [showModal, setShowModal] = useState(false);
  const [vehicleType, setVehicleType] = useState('Tata 407 (3.5T)');
  const [capacity, setCapacity] = useState<number>(45);
  const [originLocation, setOriginLocation] = useState<UnifiedLocation>(
    KARNATAKA_LOCATION_PRESETS.hubballi
  );
  const [destinationLocation, setDestinationLocation] = useState<UnifiedLocation>(
    KARNATAKA_LOCATION_PRESETS.belagavi
  );
  const [distanceKm, setDistanceKm] = useState<number>(98);
  const [tariff, setTariff] = useState<number>(15.0);
  const [cleaningCharge, setCleaningCharge] = useState<number>(300);
  const [labourCharge, setLabourCharge] = useState<number>(600);
  const [maintenanceCharge, setMaintenanceCharge] = useState<number>(400);
  const [isBackhaul, setIsBackhaul] = useState(true);
  const [availableFrom, setAvailableFrom] = useState(() =>
    new Date().toISOString().split('T')[0]
  );
  const [availableUntil, setAvailableUntil] = useState(() =>
    new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString().split('T')[0]
  );
  const [submittingRoute, setSubmittingRoute] = useState(false);

  const surcharges = {
    cleaning_charge: cleaningCharge,
    labour_charge: labourCharge,
    maintenance_charge: maintenanceCharge,
  };
  const estimatedTrip1Price = computeEstimatedTrip1Price(
    distanceKm,
    tariff,
    isBackhaul,
    surcharges
  );

  const myRoutes = routes.filter((r) => r.transporter_id === profile?.uid);
  const myDeals = deals.filter((d) => d.transporter_id === profile?.uid);

  const handleDeclareRoute = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!profile) return;
    try {
      setSubmittingRoute(true);
      await declareTransporterRoute(
        profile.uid,
        profile.name,
        profile.trust_score,
        vehicleType,
        Number(capacity),
        originLocation,
        destinationLocation,
        Number(distanceKm),
        isBackhaul,
        Number(tariff),
        surcharges,
        Boolean(profile.is_demo || isDemoMode),
        {
          availableFrom: `${availableFrom}T00:00:00Z`,
          availableUntil: `${availableUntil}T23:59:59Z`,
          demoOwnerUid: profile.demo_owner_uid ?? sessionUid,
        }
      );
      setShowModal(false);
    } catch (err) {
      console.error('Failed to declare route:', err);
    } finally {
      setSubmittingRoute(false);
    }
  };

  return (
    <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-4 sm:py-8 space-y-5 sm:space-y-8">
      {/* Banner */}
      <div className="bg-gradient-to-r from-amber-800 via-amber-700 to-yellow-700 rounded-2xl sm:rounded-3xl p-5 sm:p-8 text-white shadow-xl flex flex-col md:flex-row items-start md:items-center justify-between gap-4 sm:gap-6">
        <div>
          <div className="flex items-center space-x-2 text-amber-200 text-[11px] sm:text-xs font-semibold uppercase tracking-wider">
            <Truck className="w-4 h-4 shrink-0" />
            <span>Transporter Freight &amp; Dispatch Board (v3.0)</span>
          </div>
          <h1 className="text-xl sm:text-3xl font-extrabold mt-1 tracking-tight">
            {profile?.name}
          </h1>
          <p className="text-amber-100 text-xs sm:text-sm mt-1 max-w-xl">
            Declare GPS-backed freight corridors with time-window matching, automatic Trip 1 27.5%
            backhaul discount preview, and dual-stage PIN custody.
          </p>
        </div>

        <button
          onClick={() => setShowModal(true)}
          className="w-full sm:w-auto px-5 py-3 bg-white text-amber-900 hover:bg-amber-50 font-bold text-sm rounded-2xl shadow-lg flex items-center justify-center space-x-2 shrink-0"
        >
          <Plus className="w-4 h-4 text-amber-700" />
          <span>Declare New Route</span>
        </button>
      </div>

      {/* Active Trips */}
      {myDeals.length > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <div className="flex items-center space-x-2">
              <KeyRound className="w-5 h-5 text-amber-600" />
              <h2 className="text-base font-bold text-slate-900">
                Assigned Transit Trips &amp; Dual-Stage Custody PINs
              </h2>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {myDeals.map((deal) => (
              <TransporterDealCard
                key={deal.deal_id}
                deal={deal}
                getUserDisplayName={getUserDisplayName}
              />
            ))}
          </div>
        </div>
      )}

      {/* Declared Routes */}
      <div className="space-y-4">
        <h2 className="text-xl font-bold text-slate-900">
          Your Declared Freight Corridors ({myRoutes.length})
        </h2>
        {routesLoading ? (
          <div className="p-12 text-center text-slate-400 text-sm">Loading routes...</div>
        ) : myRoutes.length === 0 ? (
          <div className="bg-white rounded-3xl border border-dashed border-slate-300 p-12 text-center space-y-3">
            <Truck className="w-10 h-10 text-slate-300 mx-auto" />
            <div className="text-sm font-bold text-slate-700">No Routes Declared Yet</div>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
            {myRoutes.map((route) => {
              const untilMs = toDateMs(route.available_until);
              const carrierTrust =
                usersMap[route.transporter_id]?.trust_score ?? profile?.trust_score ?? 3.5;
              return (
                <div
                  key={route.route_id}
                  className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 space-y-3"
                >
                  <div className="flex items-start justify-between">
                    <div>
                      <span className="text-xs font-bold text-amber-900 bg-amber-50 px-2.5 py-0.5 rounded-full border border-amber-200">
                        {route.vehicle_type}
                      </span>
                      <h3 className="text-base font-extrabold text-slate-900 mt-2">
                        {route.origin_location.village} → {route.destination_location.village}
                      </h3>
                    </div>
                    <span
                      className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                        route.status === 'AVAILABLE'
                          ? 'bg-emerald-100 text-emerald-800'
                          : 'bg-slate-200 text-slate-700'
                      }`}
                    >
                      {route.status}
                    </span>
                  </div>

                  <div className="space-y-1.5 text-xs text-slate-600 pt-2 border-t border-slate-100">
                    <div className="flex justify-between items-center">
                      <span>Trip 1 Price {route.is_backhaul ? '(27.5% Backhaul Applied)' : ''}:</span>
                      <span className="text-base font-extrabold text-emerald-800">
                        {formatINR(route.estimated_trip1_price)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span>Distance &amp; Capacity:</span>
                      <span className="font-semibold">
                        {route.declared_distance_km} km • {route.capacity_qtl} qtl
                      </span>
                    </div>
                    {untilMs > 0 && (
                      <div className="flex items-center gap-1 text-[11px] text-slate-500">
                        <Clock className="w-3 h-3" />
                        <span>Valid until {new Date(untilMs).toLocaleDateString('en-IN')}</span>
                      </div>
                    )}
                    <div className="grid grid-cols-3 gap-1.5 text-[10px] text-center pt-1">
                      <div className="p-1.5 rounded bg-slate-50 border">
                        Cleaning {formatINR(route.surcharges.cleaning_charge)}
                      </div>
                      <div className="p-1.5 rounded bg-slate-50 border">
                        Labour {formatINR(route.surcharges.labour_charge)}
                      </div>
                      <div className="p-1.5 rounded bg-slate-50 border">
                        Maint {formatINR(route.surcharges.maintenance_charge)}
                      </div>
                    </div>
                  </div>

                  <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
                    <span className="flex items-center text-amber-600 font-semibold">
                      <Star className="w-3.5 h-3.5 fill-amber-500 mr-1" />
                      {carrierTrust.toFixed(1)}★
                    </span>
                    <span>{route.is_backhaul ? 'Backhaul' : 'Headhaul'}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Declare Route Modal */}
      {showModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4">
          <div className="bg-white rounded-t-3xl sm:rounded-3xl max-w-xl w-full p-5 sm:p-8 pb-safe space-y-5 shadow-2xl border border-slate-200 max-h-[92dvh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h3 className="text-lg font-bold text-slate-900">Declare Freight Corridor (v3.0)</h3>
              <button
                onClick={() => setShowModal(false)}
                className="text-slate-400 hover:text-slate-600 font-bold"
              >
                ✕
              </button>
            </div>

            <form onSubmit={handleDeclareRoute} className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Vehicle Type</label>
                  <select
                    value={vehicleType}
                    onChange={(e) => setVehicleType(e.target.value)}
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs bg-white"
                  >
                    <option value="Tata 407 (3.5T)">Tata 407 (3.5 Ton)</option>
                    <option value="Mahindra Bolero Pickup (1.7T)">Bolero Pickup (1.7 Ton)</option>
                    <option value="Eicher Pro 2049 (4.9T)">Eicher Pro (4.9 Ton)</option>
                    <option value="Ashok Leyland Dost (2.5T)">Ashok Leyland Dost (2.5 Ton)</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Capacity (Quintals)</label>
                  <input
                    type="number"
                    min="5"
                    value={capacity}
                    onChange={(e) => setCapacity(Number(e.target.value))}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Available From</label>
                  <input
                    type="date"
                    value={availableFrom}
                    onChange={(e) => setAvailableFrom(e.target.value)}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Available Until</label>
                  <input
                    type="date"
                    min={availableFrom}
                    value={availableUntil}
                    onChange={(e) => setAvailableUntil(e.target.value)}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs"
                  />
                </div>
              </div>

              <LocationPicker
                value={originLocation}
                onChange={setOriginLocation}
                label="Origin Location"
                compact
              />
              <LocationPicker
                value={destinationLocation}
                onChange={setDestinationLocation}
                label="Destination Location"
                compact
              />

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Distance (km)</label>
                  <input
                    type="number"
                    min="5"
                    value={distanceKm}
                    onChange={(e) => setDistanceKm(Number(e.target.value))}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-bold text-slate-700">Tariff (₹ / km)</label>
                  <input
                    type="number"
                    min="5"
                    step="0.5"
                    value={tariff}
                    onChange={(e) => setTariff(Number(e.target.value))}
                    required
                    className="w-full py-2 px-3 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="text-[10px] font-bold text-slate-500 block">Cleaning (₹)</label>
                  <input
                    type="number"
                    min="0"
                    value={cleaningCharge}
                    onChange={(e) => setCleaningCharge(Number(e.target.value))}
                    className="w-full px-2 py-1.5 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
                <div>
                  <label className="text-[10px] font-bold text-slate-500 block">Labour (₹)</label>
                  <input
                    type="number"
                    min="0"
                    value={labourCharge}
                    onChange={(e) => setLabourCharge(Number(e.target.value))}
                    className="w-full px-2 py-1.5 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
                <div>
                  <label className="text-[10px] font-bold text-slate-500 block">
                    Maintenance (₹)
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={maintenanceCharge}
                    onChange={(e) => setMaintenanceCharge(Number(e.target.value))}
                    className="w-full px-2 py-1.5 rounded-xl border border-slate-300 text-xs font-bold"
                  />
                </div>
              </div>

              <div className="flex items-center space-x-2">
                <input
                  type="checkbox"
                  id="backhaul_toggle"
                  checked={isBackhaul}
                  onChange={(e) => setIsBackhaul(e.target.checked)}
                  className="w-4 h-4 text-amber-600 rounded"
                />
                <label htmlFor="backhaul_toggle" className="text-xs font-semibold text-slate-700">
                  Empty return backhaul (applies 27.5% Trip 1 freight discount)
                </label>
              </div>

              <div className="p-4 bg-amber-50 border border-amber-200 rounded-2xl text-xs flex justify-between items-center">
                <span className="font-bold text-amber-950">Estimated Trip 1 Price:</span>
                <span className="text-base font-black text-amber-900">
                  {formatINR(estimatedTrip1Price)}
                </span>
              </div>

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
                  disabled={submittingRoute}
                  className="px-5 py-2 bg-amber-600 hover:bg-amber-700 text-white text-xs font-bold rounded-xl"
                >
                  {submittingRoute ? 'Declaring...' : 'Declare Route'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
