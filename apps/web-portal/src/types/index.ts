export type UserRole = 'farmer' | 'wholesaler' | 'transporter';

export type UserStatus = 'PROVISIONAL' | 'VERIFIED';

export type PreferredLanguage = 'en' | 'kn' | 'hi' | 'mr' | 'pa';

export type CropId =
  | 'tomato'
  | 'onion'
  | 'green_chilli'
  | 'potato'
  | 'paddy'
  | 'maize'
  | 'cotton'
  | 'banana'
  | 'turmeric'
  | 'wheat'
  | 'mustard'
  | 'bajra'
  | 'gram';

export type IrrigationType = 'drip' | 'sprinkler' | 'flood' | 'rainfed';

export type InputWeightUnit = 'qtl' | 'kg' | 'ton' | 'maund';
export type PlotAreaUnit = 'acre' | 'hectare' | 'bigha' | 'guntha' | 'killa';
export type SoilLabel = 'black_soil' | 'red_soil' | 'alluvial' | 'sandy' | 'district_default';
export type LocationSource = 'gps' | 'geocode' | 'manual';

export interface UnifiedLocation {
  state_code: string;
  state: string;
  district_code: string;
  district: string;
  taluk?: string | null;
  village: string;
  pincode?: string | null;
  nearest_mandi_id?: string | null;
  formatted_address: string;
  lat: number;
  lng: number;
  geohash: string;
  source: LocationSource;
}

export interface SoilProfile {
  ph: number;
  ec: number;
  oc: number;
  n: number;
  p: number;
  k: number;
  source: string;
  updated_at?: any;
}

export interface UserProfile {
  uid: string;
  role: UserRole;
  user_status: UserStatus;
  name: string;
  location: UnifiedLocation;
  preferred_language: PreferredLanguage;
  trust_score: number;
  rating_sum: number;
  rating_count: number;
  completed_deals_count: number;
  payment_defaults_count: number;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
}

export interface PrivateUserProfile {
  email?: string;
  phone?: string | null;
  soil_profile?: SoilProfile | null;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at?: any;
  updated_at?: any;
}

export interface FarmPlot {
  plot_id: string;
  user_id: string;
  plot_name: string;
  location: UnifiedLocation;
  area_acres: number;
  area_value?: number;
  input_unit: PlotAreaUnit;
  irrigation_type: IrrigationType;
  pump_discharge_lph?: number | null;
  soil_label?: SoilLabel;
  soil_type?: 'black_cotton' | 'alluvial' | 'red_loamy' | null;
  texture_class?: 'sandy' | 'sandy_loam' | 'loam' | 'clay_loam' | 'clay' | null;
  current_crop_id: CropId;
  sowing_date: string; // YYYY-MM-DD
  establishment_method?: 'transplanted' | 'dsr' | null;
  last_irrigated_at?: any;
  soil_profile?: SoilProfile | null;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
}

export type BatchStatus =
  | 'DRAFT'
  | 'PENDING_SIMULATION'
  | 'SIMULATING'
  | 'LISTED_ACTIVE'
  | 'MATCHED_IN_TRANSIT'
  | 'FULFILLED';

export type SimulationState = 'IDLE' | 'AWAITING_BIDS' | 'COMPLETED' | 'FAILED';

export type ChannelType = 'DIRECT_BUYER' | 'APMC_MANDI' | 'COLD_STORAGE';
export type DeliveryTerm = 'EX_FARM' | 'FOR_MANDI';
export type MandiFeeMode = 'karnataka_statutory' | 'passthrough_estimate';
export type DispatchMode = 'SINGLE_TRIP' | 'SPLIT_LOAD' | 'FARMGATE_PICKUP' | 'COLD_HOLD';

export interface RecommendationCard {
  rank: number;
  channel_type: ChannelType;
  channel_name: string;
  delivery_term: DeliveryTerm;
  mandi_fee_mode: MandiFeeMode;
  statutory_note?: string;
  bid_id: string | null;
  buyer_id: string | null;
  route_id: string | null;
  transporter_id: string | null;
  dispatch_mode: DispatchMode;
  trips_required: number;
  hold_days?: number;
  distance_km: number;
  is_backhaul: boolean;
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
  rationale_template_id: string;
  economic_rationale: string;
  economic_rationale_localized: Record<string, string>;
  warnings: string[];
}

export type AIRecommendation = RecommendationCard;

export interface RejectedBidEntry {
  bid_id: string;
  buyer_id?: string;
  route_id?: string;
  reason: string;
  buyer_trust?: number;
  offered_price_per_qtl?: number;
}

export interface InventoryBatch {
  batch_id: string;
  farmer_id: string;
  plot_id: string | null;
  crop_id: CropId;
  variety: string;
  custom_variety: string | null;
  quantity_qtl: number;
  input_unit: InputWeightUnit;
  lot_policy: 'WHOLE_LOT';
  harvest_date: string; // YYYY-MM-DD
  location: UnifiedLocation;
  status: BatchStatus;
  simulation_state: SimulationState;
  bid_count: number;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
  // Optional legacy fallback fields for offline/local state
  floor_price_per_qtl?: number;
  ai_recommendations?: RecommendationCard[];
  rejected_bids?: RejectedBidEntry[];
}

export interface BatchPrivateTerms {
  batch_id: string;
  farmer_id: string;
  floor_price_per_qtl: number;
  exact_pickup_location: UnifiedLocation;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
}

export interface BatchAdvisory {
  run_id: string;
  batch_id: string;
  farmer_id: string;
  simulation_state: SimulationState;
  recommendations: RecommendationCard[];
  rejected_bids: RejectedBidEntry[];
  data_sources?: Record<string, any>;
  is_demo: boolean;
  demo_owner_uid: string | null;
  created_at: any;
  updated_at?: any;
}

export type BidStatus = 'OPEN' | 'ACCEPTED' | 'NOT_SELECTED' | 'WITHDRAWN' | 'EXPIRED';

export interface BuyerBid {
  bid_id: string;
  batch_id: string;
  farmer_id: string;
  buyer_id: string;
  offered_price_per_qtl: number;
  delivery_term: DeliveryTerm;
  delivery_location: UnifiedLocation | null;
  bid_revision: number;
  expires_at: any;
  status: BidStatus;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
}

export type RouteStatus = 'AVAILABLE' | 'CLAIMED' | 'EXPIRED';

export interface RouteSurcharges {
  cleaning_charge: number;
  labour_charge: number;
  maintenance_charge: number;
}

export interface TransporterRoute {
  route_id: string;
  transporter_id: string;
  vehicle_type: string;
  capacity_qtl: number;
  origin_location: UnifiedLocation;
  destination_location: UnifiedLocation;
  available_from: any;
  available_until: any;
  declared_distance_km: number;
  tariff_per_km: number;
  is_backhaul: boolean;
  surcharges: RouteSurcharges;
  estimated_trip1_price: number; // Includes 27.5% Trip 1 backhaul discount if is_backhaul == true
  status: RouteStatus;
  claimed_batch_id: string | null;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
}

export type DealStatus =
  | 'MATCHED'
  | 'PICKUP_VERIFIED'
  | 'FULFILLED'
  | 'CANCELLED'
  | 'DISPUTED'
  | 'EXPIRED';

export type PaymentStatus = 'PENDING' | 'FARMER_CONFIRMED_RECEIVED' | 'DISPUTED';

export interface DealVerificationStatus {
  farmgate_verified: boolean;
  scale_verified: boolean;
  farmgate_verified_at: any | null;
  scale_verified_at: any | null;
}

export interface DealSecret {
  farmgate_otp?: string;
  scale_otp?: string;
  expires_at?: any;
  created_at?: any;
}

export interface DealRatings {
  farmer_to_buyer: number | null;
  buyer_to_farmer: number | null;
  farmer_to_transporter: number | null;
  buyer_to_transporter: number | null;
}

export interface DealAndReview {
  deal_id: string;
  batch_id: string;
  bid_id: string;
  bid_revision_locked: number;
  route_id: string | null;
  crop_id?: CropId;
  quantity_qtl?: number;
  farmer_id: string;
  buyer_id: string;
  transporter_id: string | null;
  delivery_term: DeliveryTerm;
  trips_required: number;
  agreed_price_per_qtl: number;
  agreed_net_realization_estimate: number;
  exact_pickup_location?: UnifiedLocation | null;
  recommendation_snapshot?: RecommendationCard | null;
  status: DealStatus;
  matched_at?: any;
  pickup_deadline?: any;
  verification_status: DealVerificationStatus;
  verification_pins?: DealVerificationStatus; // Legacy fallback compatibility
  payment_status: PaymentStatus;
  payment_confirmed_at?: any | null;
  ratings: DealRatings;
  is_demo: boolean;
  demo_owner_uid: string | null;
  schema_version: '3.0';
  created_at: any;
  updated_at?: any;
}

export interface UserNotification {
  notification_id: string;
  user_id: string;
  type: string;
  channel: string;
  title: string;
  body: string;
  read: boolean;
  dispatched_at?: any;
  is_demo: boolean;
  demo_owner_uid: string | null;
  created_at: any;
}
