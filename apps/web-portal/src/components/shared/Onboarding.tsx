import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { createUserProfile } from '../../services/firebase';
import { KARNATAKA_LOCATION_PRESETS } from '../../data/cropCatalog';
import { LocationPicker } from './LocationPicker';
import type { PreferredLanguage, UnifiedLocation, UserRole } from '../../types';
import { Sprout, Store, Truck, ArrowRight, User, Mail, Globe } from 'lucide-react';

export const Onboarding: React.FC = () => {
  const { user, profile, loading: authLoading, reloadProfile } = useAuth();
  const navigate = useNavigate();

  const [name, setName] = useState(user?.displayName || '');
  const [email, setEmail] = useState(user?.email || '');
  const [role, setRole] = useState<UserRole>('farmer');
  const [preferredLanguage, setPreferredLanguage] = useState<PreferredLanguage>('en');
  const [location, setLocation] = useState<UnifiedLocation>(KARNATAKA_LOCATION_PRESETS.hubballi);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (user?.displayName && !name) {
      setName(user.displayName);
    }
    if (user?.email && !email) {
      setEmail(user.email);
    }
  }, [user, name, email]);

  useEffect(() => {
    if (!authLoading) {
      if (!user) {
        navigate('/login', { replace: true });
      } else if (profile) {
        navigate(`/${profile.role}`, { replace: true });
      }
    }
  }, [authLoading, user, profile, navigate]);

  if (authLoading || (user && profile)) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center p-4 bg-slate-50">
        <div className="text-center space-y-3">
          <div className="w-8 h-8 border-2 border-emerald-600 border-t-transparent rounded-full animate-spin mx-auto"></div>
          <p className="text-xs text-slate-500 font-medium">Checking your account details...</p>
        </div>
      </div>
    );
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setError('Please provide your full name');
      return;
    }
    if (!location.state.trim() || !location.district.trim() || !location.village.trim()) {
      setError('Please enter your State, District, and Village');
      return;
    }
    if (isNaN(location.lat) || isNaN(location.lng)) {
      setError('Please enter valid numeric latitude and longitude');
      return;
    }

    try {
      setSubmitting(true);
      setError('');
      const uid = user?.uid || 'user_' + Date.now();
      await createUserProfile(
        uid,
        name.trim(),
        email,
        role,
        {
          ...location,
          formatted_address:
            location.formatted_address.trim() ||
            `${location.village}, ${location.district}, ${location.state}`,
        },
        preferredLanguage
      );
      await reloadProfile();
      navigate(`/${role}`);
    } catch (err: any) {
      setError(err?.message || 'Failed to create profile');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-[calc(100dvh-3.5rem)] flex items-center justify-center p-3 sm:p-4 bg-gradient-to-b from-slate-50 to-emerald-50/40">
      <div className="max-w-xl w-full bg-white rounded-2xl shadow-xl border border-slate-200 p-5 sm:p-8 space-y-5 sm:space-y-6">
        <div>
          <span className="text-xs uppercase font-bold tracking-wider text-emerald-700 bg-emerald-50 px-2.5 py-1 rounded-full border border-emerald-200">
            Step 1 of 1: Profile Setup (v3.0)
          </span>
          <h2 className="text-2xl font-bold text-slate-900 mt-3">Complete Your Profile</h2>
          <p className="text-sm text-slate-500">
            Select your role, preferred advisory language, and GPS location. Email is isolated in your private subcollection.
          </p>
        </div>

        {error && (
          <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-6">
          {/* Role Selection */}
          <div className="space-y-2">
            <label className="text-xs font-semibold text-slate-700 uppercase tracking-wider">
              I am joining as:
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 sm:gap-3">
              <button
                type="button"
                onClick={() => setRole('farmer')}
                className={`p-3 sm:p-4 rounded-xl border text-left transition-all flex sm:block items-center gap-3 ${
                  role === 'farmer'
                    ? 'border-emerald-600 bg-emerald-50/80 ring-2 ring-emerald-500/20 shadow-sm'
                    : 'border-slate-200 hover:border-slate-300'
                }`}
              >
                <div
                  className={`w-9 h-9 sm:w-8 sm:h-8 rounded-lg flex items-center justify-center sm:mb-2 shrink-0 ${
                    role === 'farmer' ? 'bg-emerald-600 text-white' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  <Sprout className="w-4 h-4" />
                </div>
                <div>
                  <div className="font-bold text-xs text-slate-900">Farmer</div>
                  <div className="text-[11px] text-slate-500 mt-0.5">Sell harvest &amp; accept bids</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setRole('wholesaler')}
                className={`p-3 sm:p-4 rounded-xl border text-left transition-all flex sm:block items-center gap-3 ${
                  role === 'wholesaler'
                    ? 'border-blue-600 bg-blue-50/80 ring-2 ring-blue-500/20 shadow-sm'
                    : 'border-slate-200 hover:border-slate-300'
                }`}
              >
                <div
                  className={`w-9 h-9 sm:w-8 sm:h-8 rounded-lg flex items-center justify-center sm:mb-2 shrink-0 ${
                    role === 'wholesaler' ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  <Store className="w-4 h-4" />
                </div>
                <div>
                  <div className="font-bold text-xs text-slate-900">Wholesaler / Buyer</div>
                  <div className="text-[11px] text-slate-500 mt-0.5">Bid on verified crops</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setRole('transporter')}
                className={`p-3 sm:p-4 rounded-xl border text-left transition-all flex sm:block items-center gap-3 ${
                  role === 'transporter'
                    ? 'border-amber-600 bg-amber-50/80 ring-2 ring-amber-500/20 shadow-sm'
                    : 'border-slate-200 hover:border-slate-300'
                }`}
              >
                <div
                  className={`w-9 h-9 sm:w-8 sm:h-8 rounded-lg flex items-center justify-center sm:mb-2 shrink-0 ${
                    role === 'transporter' ? 'bg-amber-600 text-white' : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  <Truck className="w-4 h-4" />
                </div>
                <div>
                  <div className="font-bold text-xs text-slate-900">Transporter</div>
                  <div className="text-[11px] text-slate-500 mt-0.5">Monetize backhauls</div>
                </div>
              </button>
            </div>
          </div>

          {/* Full Name & Language */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-700">Full Name</label>
              <div className="relative">
                <User className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Ramesh Patel"
                  required
                  className="w-full pl-10 pr-3 py-2.5 rounded-xl border border-slate-300 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-700">Advisory Language</label>
              <div className="relative">
                <Globe className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
                <select
                  value={preferredLanguage}
                  onChange={(e) => setPreferredLanguage(e.target.value as PreferredLanguage)}
                  className="w-full pl-10 pr-3 py-2.5 rounded-xl border border-slate-300 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-600"
                >
                  <option value="en">English</option>
                  <option value="kn">ಕನ್ನಡ (Kannada)</option>
                  <option value="hi">हिन्दी (Hindi)</option>
                  <option value="mr">मराठी (Marathi)</option>
                </select>
              </div>
            </div>
          </div>

          {/* Private Email (isolated into /private/profile) */}
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-700">
              Email Address <span className="text-[10px] text-slate-400 font-normal">(stored privately)</span>
            </label>
            <div className="relative">
              <Mail className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
              <input
                type="email"
                value={email || 'demo@kisaansaathi.in'}
                readOnly
                className="w-full pl-10 pr-4 py-2.5 rounded-xl border border-slate-200 bg-slate-50 text-sm text-slate-500 cursor-not-allowed"
              />
            </div>
          </div>

          {/* Unified Location Picker */}
          <LocationPicker
            value={location}
            onChange={setLocation}
            label="Primary Marketplace Location & GPS"
          />

          {/* Default Trust Score & Status info */}
          <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-[11px] text-slate-600 space-y-1">
            <div className="font-semibold text-slate-800">New Trader Baseline:</div>
            <div>• Initial Status: <span className="font-medium text-amber-700">PROVISIONAL</span></div>
            <div>• Baseline Trust Rating: <span className="font-medium text-amber-700">3.5★</span> (Bayesian prior until 3 deals complete)</div>
            <div>• Upgrades to <span className="font-medium text-emerald-700">VERIFIED</span> after 3 completed handshake deliveries.</div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full py-3 px-4 bg-emerald-600 hover:bg-emerald-700 text-white font-semibold text-sm rounded-xl shadow-md shadow-emerald-600/20 transition-all flex items-center justify-center space-x-2"
          >
            <span>{submitting ? 'Setting up Profile...' : 'Complete Profile & Enter Dashboard'}</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </form>
      </div>
    </div>
  );
};
