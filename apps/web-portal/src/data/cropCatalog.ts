import type { CropId, InputWeightUnit, PlotAreaUnit, UnifiedLocation } from '../types';

export type CropClass =
  | 'perishable_horticulture'
  | 'semi_perishable'
  | 'bulk_grain'
  | 'fibre_spice';

export interface CropCatalogItem {
  crop_id: CropId;
  display_name: string;
  agmarknet_name: string;
  aliases: string[];
  varieties: string[];
  crop_class: CropClass;
  max_trips_override: number;
  post_harvest: {
    shrinkage_pct_per_100km: [number, number];
    default_sigma: number;
    ambient_shelf_life_days: [number, number];
    max_cold_storage_days: number;
    cold_storage_inr_qtl_mo: [number, number];
    cold_storage_shrinkage_pct_mo: number;
    storage_shrinkage_pct_per_month: number;
    ambient_storage_eligible: boolean;
    ambient_storage_shrinkage_pct_mo: number | null;
    msp_eligible: boolean;
  };
  agronomy: {
    irrigation_model: 'water_balance' | 'paddy_awd';
    water_need_mm_season: [number, number];
    kc_ini: number;
    kc_mid: number;
    kc_end: number;
    stage_days: { initial: number; development: number; mid_season: number; late_season: number };
    root_depth_ini_m: number;
    root_depth_max_m: number;
    mad_fraction: number;
    effective_rain_threshold_mm: number;
    kc_by_stage: { initial: number; development: number; mid_season: number; late_season: number };
    growth_stages_days: { initial: number; development: number; mid_season: number; late_season: number };
    optimal_ph_range: [number, number];
    npk_kg_per_ha: { n: number; p: number; k: number };
    disease_labels: string[];
    seasonal_risks: string[];
  };
}

export const CROP_CATALOG: Record<CropId, CropCatalogItem> = {
  "tomato": {
    "crop_id": "tomato",
    "display_name": "Tomato",
    "agmarknet_name": "Tomato",
    "aliases": [
      "tomato",
      "tomatoes"
    ],
    "varieties": [
      "Vaishali Red",
      "Hybrid",
      "Nati",
      "Arka Rakshak"
    ],
    "crop_class": "perishable_horticulture",
    "max_trips_override": 3,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        1.2,
        1.8
      ],
      "default_sigma": 1.5,
      "ambient_shelf_life_days": [
        3,
        5
      ],
      "max_cold_storage_days": 21,
      "cold_storage_inr_qtl_mo": [
        110,
        130
      ],
      "cold_storage_shrinkage_pct_mo": 4.0,
      "ambient_storage_eligible": false,
      "ambient_storage_shrinkage_pct_mo": null,
      "msp_eligible": false,
      "storage_shrinkage_pct_per_month": 4.0
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        400,
        600
      ],
      "kc_ini": 0.6,
      "kc_mid": 1.15,
      "kc_end": 0.8,
      "stage_days": {
        "initial": 30,
        "development": 40,
        "mid_season": 40,
        "late_season": 25
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.7,
      "mad_fraction": 0.4,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.0
      ],
      "npk_kg_per_ha": {
        "n": 120,
        "p": 80,
        "k": 80
      },
      "disease_labels": [
        "tomato_early_blight",
        "tomato_late_blight",
        "tomato_leaf_curl",
        "tomato_bacterial_spot",
        "healthy"
      ],
      "seasonal_risks": [
        "late_blight_cool_humid"
      ],
      "kc_by_stage": {
        "initial": 0.6,
        "development": 0.85,
        "mid_season": 1.15,
        "late_season": 0.8
      },
      "growth_stages_days": {
        "initial": 30,
        "development": 40,
        "mid_season": 40,
        "late_season": 25
      }
    }
  },
  "onion": {
    "crop_id": "onion",
    "display_name": "Onion",
    "agmarknet_name": "Onion",
    "aliases": [
      "onion",
      "onions"
    ],
    "varieties": [
      "Nashik Red",
      "Bellary Red",
      "Pune Fursungi"
    ],
    "crop_class": "semi_perishable",
    "max_trips_override": 6,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.2,
        0.4
      ],
      "default_sigma": 0.3,
      "ambient_shelf_life_days": [
        30,
        45
      ],
      "max_cold_storage_days": 180,
      "cold_storage_inr_qtl_mo": [
        75,
        90
      ],
      "cold_storage_shrinkage_pct_mo": 2.0,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 3.0,
      "msp_eligible": false,
      "storage_shrinkage_pct_per_month": 2.0
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        350,
        550
      ],
      "kc_ini": 0.7,
      "kc_mid": 1.05,
      "kc_end": 0.75,
      "stage_days": {
        "initial": 20,
        "development": 35,
        "mid_season": 50,
        "late_season": 25
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.4,
      "mad_fraction": 0.3,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.0
      ],
      "npk_kg_per_ha": {
        "n": 100,
        "p": 50,
        "k": 50
      },
      "disease_labels": [
        "onion_purple_blotch",
        "onion_stemphylium_blight",
        "onion_thrips_damage",
        "healthy"
      ],
      "seasonal_risks": [],
      "kc_by_stage": {
        "initial": 0.7,
        "development": 0.9,
        "mid_season": 1.05,
        "late_season": 0.75
      },
      "growth_stages_days": {
        "initial": 20,
        "development": 35,
        "mid_season": 50,
        "late_season": 25
      }
    }
  },
  "green_chilli": {
    "crop_id": "green_chilli",
    "display_name": "Green Chilli",
    "agmarknet_name": "Green Chilli",
    "aliases": [
      "green chilli",
      "green chillies",
      "chilli",
      "chillies"
    ],
    "varieties": [
      "Byadgi",
      "Guntur",
      "Jwala"
    ],
    "crop_class": "perishable_horticulture",
    "max_trips_override": 3,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        2.0,
        2.5
      ],
      "default_sigma": 2.25,
      "ambient_shelf_life_days": [
        4,
        6
      ],
      "max_cold_storage_days": 28,
      "cold_storage_inr_qtl_mo": [
        130,
        150
      ],
      "cold_storage_shrinkage_pct_mo": 4.5,
      "ambient_storage_eligible": false,
      "ambient_storage_shrinkage_pct_mo": null,
      "msp_eligible": false,
      "storage_shrinkage_pct_per_month": 4.5
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        600,
        900
      ],
      "kc_ini": 0.6,
      "kc_mid": 1.05,
      "kc_end": 0.9,
      "stage_days": {
        "initial": 30,
        "development": 35,
        "mid_season": 40,
        "late_season": 20
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.5,
      "mad_fraction": 0.35,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.0
      ],
      "npk_kg_per_ha": {
        "n": 100,
        "p": 50,
        "k": 50
      },
      "disease_labels": [
        "chilli_leaf_curl",
        "chilli_anthracnose",
        "chilli_powdery_mildew",
        "healthy"
      ],
      "seasonal_risks": [],
      "kc_by_stage": {
        "initial": 0.6,
        "development": 0.85,
        "mid_season": 1.05,
        "late_season": 0.9
      },
      "growth_stages_days": {
        "initial": 30,
        "development": 35,
        "mid_season": 40,
        "late_season": 20
      }
    }
  },
  "potato": {
    "crop_id": "potato",
    "display_name": "Potato",
    "agmarknet_name": "Potato",
    "aliases": [
      "potato",
      "potatoes",
      "aloo"
    ],
    "varieties": [
      "Kufri Jyoti",
      "Kufri Pukhraj",
      "Chipsona"
    ],
    "crop_class": "semi_perishable",
    "max_trips_override": 6,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.1,
        0.3
      ],
      "default_sigma": 0.2,
      "ambient_shelf_life_days": [
        20,
        30
      ],
      "max_cold_storage_days": 240,
      "cold_storage_inr_qtl_mo": [
        80,
        100
      ],
      "cold_storage_shrinkage_pct_mo": 1.5,
      "ambient_storage_eligible": false,
      "ambient_storage_shrinkage_pct_mo": null,
      "msp_eligible": false,
      "storage_shrinkage_pct_per_month": 1.5
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        500,
        700
      ],
      "kc_ini": 0.5,
      "kc_mid": 1.15,
      "kc_end": 0.75,
      "stage_days": {
        "initial": 25,
        "development": 30,
        "mid_season": 45,
        "late_season": 30
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.4,
      "mad_fraction": 0.35,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        5.5,
        6.5
      ],
      "npk_kg_per_ha": {
        "n": 120,
        "p": 80,
        "k": 100
      },
      "disease_labels": [
        "potato_early_blight",
        "potato_late_blight",
        "potato_scab",
        "healthy"
      ],
      "seasonal_risks": [
        "late_blight_cool_humid"
      ],
      "kc_by_stage": {
        "initial": 0.5,
        "development": 0.85,
        "mid_season": 1.15,
        "late_season": 0.75
      },
      "growth_stages_days": {
        "initial": 25,
        "development": 30,
        "mid_season": 45,
        "late_season": 30
      }
    }
  },
  "paddy": {
    "crop_id": "paddy",
    "display_name": "Paddy (Rice)",
    "agmarknet_name": "Paddy(Dhan)(Common)",
    "aliases": [
      "paddy",
      "rice",
      "dhan",
      "chawal"
    ],
    "varieties": [
      "Sona Masoori",
      "Basmati",
      "IR-64",
      "PR-126",
      "Pusa-44"
    ],
    "crop_class": "bulk_grain",
    "max_trips_override": 10,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.05,
        0.15
      ],
      "default_sigma": 0.1,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        45,
        60
      ],
      "cold_storage_shrinkage_pct_mo": 0.5,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 0.8,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.5
    },
    "agronomy": {
      "irrigation_model": "paddy_awd",
      "water_need_mm_season": [
        900,
        1200
      ],
      "kc_ini": 1.05,
      "kc_mid": 1.2,
      "kc_end": 0.9,
      "stage_days": {
        "initial": 30,
        "development": 30,
        "mid_season": 60,
        "late_season": 30
      },
      "root_depth_ini_m": 0.1,
      "root_depth_max_m": 0.3,
      "mad_fraction": 0.2,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        5.5,
        7.0
      ],
      "npk_kg_per_ha": {
        "n": 100,
        "p": 50,
        "k": 50
      },
      "disease_labels": [
        "paddy_blast",
        "paddy_bacterial_leaf_blight",
        "paddy_brown_spot",
        "healthy"
      ],
      "seasonal_risks": [
        "false_smut_high_humidity"
      ],
      "kc_by_stage": {
        "initial": 1.05,
        "development": 1.15,
        "mid_season": 1.2,
        "late_season": 0.9
      },
      "growth_stages_days": {
        "initial": 30,
        "development": 30,
        "mid_season": 60,
        "late_season": 30
      }
    }
  },
  "maize": {
    "crop_id": "maize",
    "display_name": "Maize",
    "agmarknet_name": "Maize",
    "aliases": [
      "maize",
      "corn",
      "makka",
      "makki"
    ],
    "varieties": [
      "Hybrid Yellow",
      "Sweet Corn",
      "HQPM-1"
    ],
    "crop_class": "bulk_grain",
    "max_trips_override": 10,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.05,
        0.15
      ],
      "default_sigma": 0.1,
      "ambient_shelf_life_days": [
        120,
        180
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        40,
        55
      ],
      "cold_storage_shrinkage_pct_mo": 0.5,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 1.0,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.5
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        500,
        800
      ],
      "kc_ini": 0.3,
      "kc_mid": 1.2,
      "kc_end": 0.6,
      "stage_days": {
        "initial": 20,
        "development": 35,
        "mid_season": 40,
        "late_season": 30
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 1.0,
      "mad_fraction": 0.55,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        5.8,
        7.0
      ],
      "npk_kg_per_ha": {
        "n": 120,
        "p": 60,
        "k": 40
      },
      "disease_labels": [
        "maize_turcicum_leaf_blight",
        "maize_fall_armyworm",
        "maize_common_rust",
        "healthy"
      ],
      "seasonal_risks": [
        "fall_armyworm_kharif"
      ],
      "kc_by_stage": {
        "initial": 0.3,
        "development": 0.75,
        "mid_season": 1.2,
        "late_season": 0.6
      },
      "growth_stages_days": {
        "initial": 20,
        "development": 35,
        "mid_season": 40,
        "late_season": 30
      }
    }
  },
  "cotton": {
    "crop_id": "cotton",
    "display_name": "Cotton",
    "agmarknet_name": "Cotton",
    "aliases": [
      "cotton",
      "kapas",
      "kapaas"
    ],
    "varieties": [
      "DCH-32",
      "Bunny Bt",
      "RCH-2"
    ],
    "crop_class": "fibre_spice",
    "max_trips_override": 6,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.05,
        0.1
      ],
      "default_sigma": 0.08,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        50,
        70
      ],
      "cold_storage_shrinkage_pct_mo": 0.3,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 0.5,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.3
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        700,
        1100
      ],
      "kc_ini": 0.35,
      "kc_mid": 1.15,
      "kc_end": 0.7,
      "stage_days": {
        "initial": 30,
        "development": 50,
        "mid_season": 60,
        "late_season": 55
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 1.2,
      "mad_fraction": 0.65,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        8.0
      ],
      "npk_kg_per_ha": {
        "n": 100,
        "p": 50,
        "k": 50
      },
      "disease_labels": [
        "cotton_bacterial_blight",
        "cotton_leaf_curl",
        "cotton_pink_bollworm",
        "healthy"
      ],
      "seasonal_risks": [
        "pink_bollworm_late_season"
      ],
      "kc_by_stage": {
        "initial": 0.35,
        "development": 0.75,
        "mid_season": 1.15,
        "late_season": 0.7
      },
      "growth_stages_days": {
        "initial": 30,
        "development": 50,
        "mid_season": 60,
        "late_season": 55
      }
    }
  },
  "banana": {
    "crop_id": "banana",
    "display_name": "Banana",
    "agmarknet_name": "Banana",
    "aliases": [
      "banana",
      "bananas",
      "kela"
    ],
    "varieties": [
      "Yelakki",
      "Robusta",
      "Grand Naine"
    ],
    "crop_class": "perishable_horticulture",
    "max_trips_override": 3,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        1.5,
        2.2
      ],
      "default_sigma": 1.85,
      "ambient_shelf_life_days": [
        4,
        7
      ],
      "max_cold_storage_days": 21,
      "cold_storage_inr_qtl_mo": [
        120,
        150
      ],
      "cold_storage_shrinkage_pct_mo": 5.0,
      "ambient_storage_eligible": false,
      "ambient_storage_shrinkage_pct_mo": null,
      "msp_eligible": false,
      "storage_shrinkage_pct_per_month": 5.0
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        1200,
        2200
      ],
      "kc_ini": 0.5,
      "kc_mid": 1.1,
      "kc_end": 1.0,
      "stage_days": {
        "initial": 120,
        "development": 90,
        "mid_season": 120,
        "late_season": 60
      },
      "root_depth_ini_m": 0.2,
      "root_depth_max_m": 0.6,
      "mad_fraction": 0.35,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.5
      ],
      "npk_kg_per_ha": {
        "n": 200,
        "p": 60,
        "k": 300
      },
      "disease_labels": [
        "banana_sigatoka",
        "banana_panama_wilt",
        "banana_bunchy_top",
        "healthy"
      ],
      "seasonal_risks": [
        "panama_wilt_tr4"
      ],
      "kc_by_stage": {
        "initial": 0.5,
        "development": 0.8,
        "mid_season": 1.1,
        "late_season": 1.0
      },
      "growth_stages_days": {
        "initial": 120,
        "development": 90,
        "mid_season": 120,
        "late_season": 60
      }
    }
  },
  "turmeric": {
    "crop_id": "turmeric",
    "display_name": "Turmeric",
    "agmarknet_name": "Turmeric",
    "aliases": [
      "turmeric",
      "haldi"
    ],
    "varieties": [
      "Salem",
      "Erode",
      "Rajapuri"
    ],
    "crop_class": "fibre_spice",
    "max_trips_override": 6,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.1,
        0.2
      ],
      "default_sigma": 0.15,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        60,
        80
      ],
      "cold_storage_shrinkage_pct_mo": 1.0,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 1.5,
      "msp_eligible": false,
      "storage_shrinkage_pct_per_month": 1.0
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        1000,
        1500
      ],
      "kc_ini": 0.55,
      "kc_mid": 1.1,
      "kc_end": 0.75,
      "stage_days": {
        "initial": 45,
        "development": 75,
        "mid_season": 90,
        "late_season": 60
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.5,
      "mad_fraction": 0.4,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        5.5,
        7.0
      ],
      "npk_kg_per_ha": {
        "n": 120,
        "p": 60,
        "k": 120
      },
      "disease_labels": [
        "turmeric_leaf_blotch",
        "turmeric_leaf_spot",
        "turmeric_rhizome_rot",
        "healthy"
      ],
      "seasonal_risks": [
        "rhizome_rot_waterlogging"
      ],
      "kc_by_stage": {
        "initial": 0.55,
        "development": 0.85,
        "mid_season": 1.1,
        "late_season": 0.75
      },
      "growth_stages_days": {
        "initial": 45,
        "development": 75,
        "mid_season": 90,
        "late_season": 60
      }
    }
  },
  "wheat": {
    "crop_id": "wheat",
    "display_name": "Wheat",
    "agmarknet_name": "Wheat",
    "aliases": [
      "wheat",
      "gehun",
      "kanak"
    ],
    "varieties": [
      "HD-3086",
      "PBW-725",
      "DBW-187",
      "WH-1105"
    ],
    "crop_class": "bulk_grain",
    "max_trips_override": 10,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.03,
        0.08
      ],
      "default_sigma": 0.05,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        35,
        50
      ],
      "cold_storage_shrinkage_pct_mo": 0.3,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 0.6,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.3
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        350,
        500
      ],
      "kc_ini": 0.3,
      "kc_mid": 1.15,
      "kc_end": 0.4,
      "stage_days": {
        "initial": 20,
        "development": 30,
        "mid_season": 55,
        "late_season": 30
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 1.0,
      "mad_fraction": 0.55,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.5
      ],
      "npk_kg_per_ha": {
        "n": 150,
        "p": 60,
        "k": 40
      },
      "disease_labels": [
        "wheat_yellow_rust",
        "wheat_brown_rust",
        "wheat_loose_smut",
        "wheat_karnal_bunt",
        "healthy"
      ],
      "seasonal_risks": [
        "terminal_heat_grain_filling",
        "frost_fog_vegetative"
      ],
      "kc_by_stage": {
        "initial": 0.3,
        "development": 0.75,
        "mid_season": 1.15,
        "late_season": 0.4
      },
      "growth_stages_days": {
        "initial": 20,
        "development": 30,
        "mid_season": 55,
        "late_season": 30
      }
    }
  },
  "mustard": {
    "crop_id": "mustard",
    "display_name": "Mustard / Rapeseed",
    "agmarknet_name": "Mustard",
    "aliases": [
      "mustard",
      "sarson",
      "rai",
      "rapeseed"
    ],
    "varieties": [
      "Pusa Bold",
      "RH-749",
      "NRCHB-101"
    ],
    "crop_class": "bulk_grain",
    "max_trips_override": 10,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.03,
        0.08
      ],
      "default_sigma": 0.05,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        35,
        50
      ],
      "cold_storage_shrinkage_pct_mo": 0.3,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 0.5,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.3
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        200,
        350
      ],
      "kc_ini": 0.35,
      "kc_mid": 1.1,
      "kc_end": 0.35,
      "stage_days": {
        "initial": 20,
        "development": 30,
        "mid_season": 45,
        "late_season": 25
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.8,
      "mad_fraction": 0.5,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.5
      ],
      "npk_kg_per_ha": {
        "n": 80,
        "p": 40,
        "k": 30
      },
      "disease_labels": [
        "mustard_white_rust",
        "mustard_alternaria_blight",
        "mustard_aphid_damage",
        "healthy"
      ],
      "seasonal_risks": [
        "aphid_peak_jan_feb",
        "frost_fog_vegetative"
      ],
      "kc_by_stage": {
        "initial": 0.35,
        "development": 0.75,
        "mid_season": 1.1,
        "late_season": 0.35
      },
      "growth_stages_days": {
        "initial": 20,
        "development": 30,
        "mid_season": 45,
        "late_season": 25
      }
    }
  },
  "bajra": {
    "crop_id": "bajra",
    "display_name": "Bajra (Pearl Millet)",
    "agmarknet_name": "Bajra(Pearl Millet)",
    "aliases": [
      "bajra",
      "pearl millet",
      "sajje"
    ],
    "varieties": [
      "HHB-67 Improved",
      "GHB-558",
      "Pusa Composite-383"
    ],
    "crop_class": "bulk_grain",
    "max_trips_override": 10,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.05,
        0.1
      ],
      "default_sigma": 0.08,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        35,
        50
      ],
      "cold_storage_shrinkage_pct_mo": 0.3,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 0.6,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.3
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        300,
        500
      ],
      "kc_ini": 0.3,
      "kc_mid": 1.05,
      "kc_end": 0.35,
      "stage_days": {
        "initial": 15,
        "development": 25,
        "mid_season": 30,
        "late_season": 20
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 1.2,
      "mad_fraction": 0.55,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.5,
        8.0
      ],
      "npk_kg_per_ha": {
        "n": 80,
        "p": 40,
        "k": 20
      },
      "disease_labels": [
        "bajra_downy_mildew",
        "bajra_blast",
        "bajra_ergot",
        "healthy"
      ],
      "seasonal_risks": [
        "downy_mildew_kharif"
      ],
      "kc_by_stage": {
        "initial": 0.3,
        "development": 0.7,
        "mid_season": 1.05,
        "late_season": 0.35
      },
      "growth_stages_days": {
        "initial": 15,
        "development": 25,
        "mid_season": 30,
        "late_season": 20
      }
    }
  },
  "gram": {
    "crop_id": "gram",
    "display_name": "Gram (Chickpea)",
    "agmarknet_name": "Gram(Chana)",
    "aliases": [
      "gram",
      "chana",
      "chickpea"
    ],
    "varieties": [
      "Pusa-256",
      "JG-11",
      "JAKI-9218"
    ],
    "crop_class": "bulk_grain",
    "max_trips_override": 10,
    "post_harvest": {
      "shrinkage_pct_per_100km": [
        0.03,
        0.08
      ],
      "default_sigma": 0.05,
      "ambient_shelf_life_days": [
        180,
        365
      ],
      "max_cold_storage_days": 365,
      "cold_storage_inr_qtl_mo": [
        35,
        50
      ],
      "cold_storage_shrinkage_pct_mo": 0.3,
      "ambient_storage_eligible": true,
      "ambient_storage_shrinkage_pct_mo": 0.5,
      "msp_eligible": true,
      "storage_shrinkage_pct_per_month": 0.3
    },
    "agronomy": {
      "irrigation_model": "water_balance",
      "water_need_mm_season": [
        200,
        350
      ],
      "kc_ini": 0.4,
      "kc_mid": 1.0,
      "kc_end": 0.35,
      "stage_days": {
        "initial": 20,
        "development": 25,
        "mid_season": 40,
        "late_season": 25
      },
      "root_depth_ini_m": 0.15,
      "root_depth_max_m": 0.8,
      "mad_fraction": 0.5,
      "effective_rain_threshold_mm": 5.0,
      "optimal_ph_range": [
        6.0,
        7.5
      ],
      "npk_kg_per_ha": {
        "n": 20,
        "p": 60,
        "k": 20
      },
      "disease_labels": [
        "gram_wilt_fusarium",
        "gram_ascochyta_blight",
        "gram_pod_borer",
        "healthy"
      ],
      "seasonal_risks": [
        "wilt_fusarium_waterlogging",
        "pod_borer_flowering"
      ],
      "kc_by_stage": {
        "initial": 0.4,
        "development": 0.7,
        "mid_season": 1.0,
        "late_season": 0.35
      },
      "growth_stages_days": {
        "initial": 20,
        "development": 25,
        "mid_season": 40,
        "late_season": 25
      }
    }
  }
};

export const CROP_LIST: CropCatalogItem[] = Object.values(CROP_CATALOG);

export const SUPPORTED_STATES = [
  { code: 'KA', name: 'Karnataka' },
  { code: 'MH', name: 'Maharashtra' },
  { code: 'PB', name: 'Punjab' },
  { code: 'HR', name: 'Haryana' },
  { code: 'AP', name: 'Andhra Pradesh' },
  { code: 'TS', name: 'Telangana' },
  { code: 'TN', name: 'Tamil Nadu' },
  { code: 'KL', name: 'Kerala' },
  { code: 'GA', name: 'Goa' },
] as const;

const GEOHASH_BASE32 = '0123456789bcdefghjkmnpqrstuvwxyz';

export function encodeGeohash(lat: number, lng: number, precision = 5): string {
  const latInterval = [-90, 90];
  const lngInterval = [-180, 180];
  let geohash = '';
  const bits = [16, 8, 4, 2, 1];
  let bit = 0;
  let ch = 0;
  let even = true;

  while (geohash.length < precision) {
    if (even) {
      const mid = (lngInterval[0] + lngInterval[1]) / 2;
      if (lng > mid) {
        ch |= bits[bit];
        lngInterval[0] = mid;
      } else {
        lngInterval[1] = mid;
      }
    } else {
      const mid = (latInterval[0] + latInterval[1]) / 2;
      if (lat > mid) {
        ch |= bits[bit];
        latInterval[0] = mid;
      } else {
        latInterval[1] = mid;
      }
    }
    even = !even;
    if (bit < 4) {
      bit += 1;
    } else {
      geohash += GEOHASH_BASE32[ch];
      bit = 0;
      ch = 0;
    }
  }
  return geohash;
}

export function buildDistrictCode(stateCode: string, district: string): string {
  const slug = district
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, '_')
    .replace(/^_|_$/g, '')
    .slice(0, 6);
  return `${stateCode}_${slug || 'DIST'}`;
}

export function roundCoarseLocation(loc: UnifiedLocation): UnifiedLocation {
  const lat = Number(loc.lat.toFixed(2));
  const lng = Number(loc.lng.toFixed(2));
  return {
    ...loc,
    lat,
    lng,
    geohash: encodeGeohash(lat, lng, 5),
  };
}

export function convertToQtl(value: number, unit: InputWeightUnit): number {
  switch (unit) {
    case 'kg':
      return Number((value / 100).toFixed(2));
    case 'ton':
      return Number((value * 10).toFixed(2));
    case 'maund':
      return Number((value * 0.4).toFixed(2));
    case 'qtl':
    default:
      return Number(value.toFixed(2));
  }
}

export function convertToAcres(value: number, unit: PlotAreaUnit): number {
  switch (unit) {
    case 'hectare':
      return Number((value * 2.47105).toFixed(2));
    case 'bigha':
      return Number((value * 0.619).toFixed(2));
    case 'guntha':
      return Number((value / 40).toFixed(2));
    case 'killa':
    case 'acre':
    default:
      return Number(value.toFixed(2));
  }
}

export const KARNATAKA_LOCATION_PRESETS: Record<string, UnifiedLocation> = {
  hubballi: {
    state_code: 'KA',
    state: 'Karnataka',
    district_code: 'KA_DWD',
    district: 'Dharwad',
    taluk: 'Hubballi',
    village: 'Hubballi',
    pincode: '580025',
    nearest_mandi_id: 'apmc_hubballi_amaragol',
    formatted_address: 'Navalgund Taluk, Hubballi Mandi Road, Dharwad, Karnataka 580025',
    lat: 15.3647,
    lng: 75.124,
    geohash: encodeGeohash(15.3647, 75.124, 5),
    source: 'geocode',
  },
  belagavi: {
    state_code: 'KA',
    state: 'Karnataka',
    district_code: 'KA_BGM',
    district: 'Belagavi',
    taluk: 'Belagavi',
    village: 'Belagavi APMC',
    pincode: '590010',
    nearest_mandi_id: 'apmc_belagavi',
    formatted_address: 'Central APMC Yard, Belagavi, Karnataka 590010',
    lat: 15.8497,
    lng: 74.4977,
    geohash: encodeGeohash(15.8497, 74.4977, 5),
    source: 'geocode',
  },
  dharwad: {
    state_code: 'KA',
    state: 'Karnataka',
    district_code: 'KA_DWD',
    district: 'Dharwad',
    taluk: 'Dharwad',
    village: 'Dharwad',
    pincode: '580001',
    nearest_mandi_id: 'apmc_dharwad',
    formatted_address: 'NH4 Logistics Corridor, PB Road, Dharwad, Karnataka 580001',
    lat: 15.4589,
    lng: 75.0078,
    geohash: encodeGeohash(15.4589, 75.0078, 5),
    source: 'geocode',
  },
  kolar: {
    state_code: 'KA',
    state: 'Karnataka',
    district_code: 'KA_KLR',
    district: 'Kolar',
    taluk: 'Kolar',
    village: 'Kolar APMC',
    pincode: '563101',
    nearest_mandi_id: 'apmc_kolar',
    formatted_address: 'Kolar Tomato APMC Yard, Kolar, Karnataka 563101',
    lat: 13.1367,
    lng: 78.1292,
    geohash: encodeGeohash(13.1367, 78.1292, 5),
    source: 'geocode',
  },
  haveri: {
    state_code: 'KA',
    state: 'Karnataka',
    district_code: 'KA_HVR',
    district: 'Haveri',
    taluk: 'Byadgi',
    village: 'Byadgi',
    pincode: '581106',
    nearest_mandi_id: 'apmc_byadgi',
    formatted_address: 'Byadgi Chilli Market Road, Haveri, Karnataka 581106',
    lat: 14.7951,
    lng: 75.4004,
    geohash: encodeGeohash(14.7951, 75.4004, 5),
    source: 'geocode',
  },
  koppal: {
    state_code: 'KA',
    state: 'Karnataka',
    district_code: 'KA_KPL',
    district: 'Koppal',
    taluk: 'Gangavathi',
    village: 'Gangavathi',
    pincode: '583227',
    nearest_mandi_id: 'apmc_gangavathi',
    formatted_address: 'Koppal Highway Freight Terminal, Karnataka 583227',
    lat: 15.3456,
    lng: 76.1543,
    geohash: encodeGeohash(15.3456, 76.1543, 5),
    source: 'geocode',
  },
};
