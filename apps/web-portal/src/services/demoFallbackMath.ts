/**
 * demoFallbackMath.ts — Exact deterministic TypeScript parity with apps/crewai-engine/app/formulas.py.
 * Verified by Gate 2 to 0.00 rounding delta across all fixtures.
 */

import type {
  ChannelType,
  DeliveryTerm,
  DispatchMode,
  MandiFeeMode,
  RouteSurcharges,
} from '../types';

export const TAU_CESS = 0.015;
export const MU_COMMISSION = 0.0225;
export const DELTA_BACKHAUL = 0.275;
export const KAPPA_BUYER = 0.05;
export const KAPPA_TRANSPORTER = 0.04;
export const BAYESIAN_PRIOR_MEAN = 3.5;
export const BAYESIAN_PRIOR_WEIGHT = 3;
export const MIN_VERIFIED_TRUST = 3.5;
export const MAX_TRIPS_SPLIT_LOAD = 3;
export const OMEGA_WEIGHING_HAMALI = 15.0;
export const LABOR_RATE = 20.0;

export interface MathCostBreakdown {
  gross_revenue: number;
  c_logistics: number;
  c_mandi: number;
  c_shrinkage: number;
  c_holding: number;
  p_trust: number;
  buyer_penalty: number;
  transporter_penalty: number;
  net_realization: number;
  effective_price_per_qtl: number;
  trips_required: number;
  dispatch_mode: DispatchMode;
  mandi_fee_mode: MandiFeeMode;
  warnings: string[];
}

function round2(n: number): number {
  return Math.round((n + Number.EPSILON) * 100) / 100;
}

export function computeGrossRevenue(quantityQtl: number, pricePerQtl: number): number {
  return round2(quantityQtl * pricePerQtl);
}

export function computeTripsRequired(quantityQtl: number, capacityQtl?: number | null): number {
  if (!capacityQtl || capacityQtl <= 0) return 1;
  return Math.max(1, Math.ceil(quantityQtl / capacityQtl));
}

export function computeEstimatedTrip1Price(
  distanceKm: number,
  tariffPerKm: number,
  isBackhaul: boolean,
  surcharges: RouteSurcharges
): number {
  const dTrip1 = isBackhaul ? DELTA_BACKHAUL : 0.0;
  const freight = distanceKm * tariffPerKm * (1.0 - dTrip1);
  const sur =
    (surcharges.cleaning_charge || 0) +
    (surcharges.labour_charge || 0) +
    (surcharges.maintenance_charge || 0);
  return round2(freight + sur);
}

export function computeLogisticsCost(
  distanceKm: number,
  tariffPerKm: number,
  isBackhaul: boolean,
  quantityQtl: number,
  capacityQtl?: number | null,
  surcharges?: RouteSurcharges | null,
  deliveryTerm: DeliveryTerm = 'FOR_MANDI',
  channelType: ChannelType = 'DIRECT_BUYER'
): number {
  if (deliveryTerm === 'EX_FARM') return 0.0;

  const effDist = Math.max(0.0, distanceKm);
  const trips = computeTripsRequired(quantityQtl, capacityQtl);
  if (trips > MAX_TRIPS_SPLIT_LOAD) {
    throw new Error('EXCEEDS_MAX_TRIPS');
  }

  const dTrip1 = isBackhaul ? DELTA_BACKHAUL : 0.0;
  const cFreight =
    effDist * tariffPerKm * (1.0 - dTrip1) + (trips - 1) * effDist * tariffPerKm;

  let cSurcharges = 0.0;
  if (surcharges) {
    const tripSur =
      (surcharges.cleaning_charge || 0) +
      (surcharges.labour_charge || 0) +
      (surcharges.maintenance_charge || 0);
    cSurcharges = trips * tripSur;
  } else if (channelType === 'COLD_STORAGE' && effDist <= 0) {
    cSurcharges = 0.0;
  } else {
    cSurcharges = quantityQtl * LABOR_RATE;
  }

  return round2(cFreight + cSurcharges);
}

export function computeMandiCost(
  grossRevenue: number,
  quantityQtl: number,
  deliveryTerm: DeliveryTerm,
  feeMode: MandiFeeMode = 'karnataka_statutory',
  channelType: ChannelType = 'DIRECT_BUYER'
): number {
  if (deliveryTerm === 'EX_FARM' || channelType === 'COLD_STORAGE') return 0.0;
  const tau = feeMode === 'passthrough_estimate' ? TAU_CESS : 0.0;
  const mu = feeMode === 'passthrough_estimate' ? MU_COMMISSION : 0.0;
  return round2(grossRevenue * (tau + mu) + quantityQtl * OMEGA_WEIGHING_HAMALI);
}

export function computeShrinkageCost(
  quantityQtl: number,
  distanceKm: number,
  shrinkageRatePct: number,
  pricePerQtl: number,
  deliveryTerm: DeliveryTerm = 'FOR_MANDI'
): number {
  if (deliveryTerm === 'EX_FARM' || distanceKm <= 0) return 0.0;
  return round2(quantityQtl * (distanceKm / 100.0) * (shrinkageRatePct / 100.0) * pricePerQtl);
}

export function computeHoldingCost(
  quantityQtl: number,
  expectedPricePerQtl: number,
  holdDays: number,
  coldRentMonthly: number,
  storageShrinkagePctPerMonth: number,
  channelType: ChannelType = 'COLD_STORAGE'
): number {
  if (channelType !== 'COLD_STORAGE' || holdDays <= 0) return 0.0;
  const months = holdDays / 30.0;
  const rent = quantityQtl * coldRentMonthly * months;
  const storageLoss =
    quantityQtl * expectedPricePerQtl * (storageShrinkagePctPerMonth / 100.0) * months;
  return round2(rent + storageLoss);
}

export function computeTrustPenalties(
  grossRevenue: number,
  buyerTrustScore: number,
  transporterTrustScore: number,
  buyerStatus: 'PROVISIONAL' | 'VERIFIED' = 'VERIFIED',
  deliveryTerm: DeliveryTerm = 'FOR_MANDI',
  channelType: ChannelType = 'DIRECT_BUYER'
): { buyer_penalty: number; transporter_penalty: number; total: number } {
  let effBuyerTrust: number;
  if (channelType === 'APMC_MANDI' || channelType === 'COLD_STORAGE') {
    effBuyerTrust = 5.0;
  } else if (buyerStatus === 'PROVISIONAL') {
    effBuyerTrust = 3.5;
  } else {
    effBuyerTrust = Math.min(5.0, Math.max(1.0, buyerTrustScore));
  }

  const buyerPenalty = round2(
    grossRevenue * Math.max(0.0, (5.0 - effBuyerTrust) / 5.0) * KAPPA_BUYER
  );

  let transporterPenalty = 0.0;
  if (deliveryTerm !== 'EX_FARM') {
    const effTrans = Math.min(5.0, Math.max(1.0, transporterTrustScore));
    transporterPenalty = round2(
      grossRevenue * Math.max(0.0, (5.0 - effTrans) / 5.0) * KAPPA_TRANSPORTER
    );
  }

  return {
    buyer_penalty: buyerPenalty,
    transporter_penalty: transporterPenalty,
    total: round2(buyerPenalty + transporterPenalty),
  };
}

export function computeBayesianTrustScore(ratingSum: number, ratingCount: number): number {
  const raw =
    (BAYESIAN_PRIOR_MEAN * BAYESIAN_PRIOR_WEIGHT + ratingSum) /
    (BAYESIAN_PRIOR_WEIGHT + ratingCount);
  return Math.max(1.0, Math.min(5.0, round2(raw)));
}

export function computeNetRealization(params: {
  quantityQtl: number;
  pricePerQtl: number;
  distanceKm: number;
  tariffPerKm: number;
  isBackhaul: boolean;
  deliveryTerm: DeliveryTerm;
  shrinkageRatePct: number;
  buyerTrustScore: number;
  transporterTrustScore: number;
  capacityQtl?: number | null;
  surcharges?: RouteSurcharges | null;
  buyerStatus?: 'PROVISIONAL' | 'VERIFIED';
  channelType?: ChannelType;
  feeMode?: MandiFeeMode;
  holdDays?: number;
  coldRentMonthly?: number;
  storageShrinkagePctPerMonth?: number;
}): MathCostBreakdown {
  const channelType = params.channelType || 'DIRECT_BUYER';
  const feeMode = params.feeMode || 'karnataka_statutory';
  const buyerStatus = params.buyerStatus || 'VERIFIED';

  const gross = computeGrossRevenue(params.quantityQtl, params.pricePerQtl);
  const warnings: string[] = [];

  let tripsRequired = 1;
  let dispatchMode: DispatchMode = 'SINGLE_TRIP';
  if (params.deliveryTerm === 'EX_FARM') {
    dispatchMode = 'FARMGATE_PICKUP';
  } else {
    tripsRequired = computeTripsRequired(params.quantityQtl, params.capacityQtl);
    if (tripsRequired > MAX_TRIPS_SPLIT_LOAD) {
      throw new Error('EXCEEDS_MAX_TRIPS');
    }
    if (channelType === 'COLD_STORAGE') {
      dispatchMode = 'COLD_HOLD';
    } else if (tripsRequired > 1) {
      dispatchMode = 'SPLIT_LOAD';
      warnings.push('SPLIT_LOAD_REQUIRED');
    } else {
      dispatchMode = 'SINGLE_TRIP';
    }
  }

  const cLogistics = computeLogisticsCost(
    params.distanceKm,
    params.tariffPerKm,
    params.isBackhaul,
    params.quantityQtl,
    params.capacityQtl,
    params.surcharges,
    params.deliveryTerm,
    channelType
  );

  const cMandi = computeMandiCost(
    gross,
    params.quantityQtl,
    params.deliveryTerm,
    feeMode,
    channelType
  );

  const cShrinkage = computeShrinkageCost(
    params.quantityQtl,
    params.distanceKm,
    params.shrinkageRatePct,
    params.pricePerQtl,
    params.deliveryTerm
  );

  const cHolding = computeHoldingCost(
    params.quantityQtl,
    params.pricePerQtl,
    params.holdDays || 0,
    params.coldRentMonthly || 0,
    params.storageShrinkagePctPerMonth || 0,
    channelType
  );

  const trust = computeTrustPenalties(
    gross,
    params.buyerTrustScore,
    params.transporterTrustScore,
    buyerStatus,
    params.deliveryTerm,
    channelType
  );

  const net = round2(gross - cLogistics - cMandi - cShrinkage - cHolding - trust.total);
  const effPrice = params.quantityQtl > 0 ? round2(net / params.quantityQtl) : 0.0;

  return {
    gross_revenue: gross,
    c_logistics: cLogistics,
    c_mandi: cMandi,
    c_shrinkage: cShrinkage,
    c_holding: cHolding,
    p_trust: trust.total,
    buyer_penalty: trust.buyer_penalty,
    transporter_penalty: trust.transporter_penalty,
    net_realization: net,
    effective_price_per_qtl: effPrice,
    trips_required: tripsRequired,
    dispatch_mode: dispatchMode,
    mandi_fee_mode: feeMode,
    warnings,
  };
}
