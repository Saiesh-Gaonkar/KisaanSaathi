import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { updatePreferredLanguage } from '../../services/firebase';
import type { PreferredLanguage, UserRole } from '../../types';
import { seedDatabase, cleanDatabase } from '../../seed/seedData';
import {
  Sprout,
  Store,
  Truck,
  Star,
  LogOut,
  ShieldCheck,
  ChevronDown,
  RefreshCw,
  Trash2,
  Globe,
  Menu,
  X,
} from 'lucide-react';

export const Navbar: React.FC = () => {
  const {
    user,
    profile,
    sessionUid,
    logout,
    switchPersona,
    reloadProfile,
    isDemoActive,
    isDemoMode,
  } = useAuth();
  const navigate = useNavigate();

  const [menuOpen, setMenuOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [seedSuccess, setSeedSuccess] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [cleanSuccess, setCleanSuccess] = useState(false);

  const handleLanguageChange = async (lang: PreferredLanguage) => {
    if (!profile?.uid) return;
    await updatePreferredLanguage(profile.uid, lang);
    await reloadProfile();
  };

  const handleLogout = async () => {
    setMobileNavOpen(false);
    await logout();
    navigate('/login');
  };

  const handleRoleSwitch = (role: UserRole) => {
    switchPersona(role);
    setMenuOpen(false);
    setMobileNavOpen(false);
    navigate(`/${role}`);
  };

  const handleSeed = async () => {
    setSeeding(true);
    const ok = await seedDatabase(sessionUid ?? undefined);
    setSeeding(false);
    if (ok) {
      setSeedSuccess(true);
      setTimeout(() => setSeedSuccess(false), 3000);
    }
  };

  const handleClean = async () => {
    if (!window.confirm('Are you sure you want to clean all demo batches, bids, routes, and deals?')) {
      return;
    }
    setCleaning(true);
    const ok = await cleanDatabase(sessionUid ?? undefined);
    setCleaning(false);
    if (ok) {
      setCleanSuccess(true);
      setTimeout(() => setCleanSuccess(false), 3000);
    }
  };

  const roleMeta: Record<UserRole, { label: string; shortLabel: string; icon: any; color: string; path: string }> = {
    farmer: {
      label: 'Farmer Portal',
      shortLabel: 'Farmer',
      icon: Sprout,
      color: 'text-emerald-700 bg-emerald-100 border-emerald-300',
      path: '/farmer',
    },
    wholesaler: {
      label: 'Wholesaler Exchange',
      shortLabel: 'Buyer',
      icon: Store,
      color: 'text-blue-700 bg-blue-100 border-blue-300',
      path: '/wholesaler',
    },
    transporter: {
      label: 'Transporter Dispatch',
      shortLabel: 'Logistics',
      icon: Truck,
      color: 'text-amber-700 bg-amber-100 border-amber-300',
      path: '/transporter',
    },
  };

  const currentRole = profile?.role || 'farmer';
  const roleConfig = roleMeta[currentRole];
  const IconComponent = roleConfig?.icon || Sprout;

  const showDemoTools = Boolean(user && (isDemoActive || isDemoMode || profile?.uid?.startsWith('demo_')));

  return (
    <header className="sticky top-0 z-40 bg-white/95 backdrop-blur border-b border-slate-200 shadow-sm">
      <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-14 sm:h-16 gap-2">
          {/* Brand Logo & Title */}
          <div className="flex items-center space-x-2 sm:space-x-3 min-w-0">
            <Link to={roleConfig?.path || '/'} className="flex items-center space-x-2 group min-w-0">
              <div className="w-9 h-9 sm:w-10 sm:h-10 rounded-xl bg-gradient-to-tr from-emerald-700 to-green-600 flex items-center justify-center text-white shadow-md shadow-emerald-700/20 group-hover:scale-105 transition-transform shrink-0">
                <Sprout className="w-5 h-5 sm:w-6 sm:h-6" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center space-x-1.5">
                  <span className="font-bold text-base sm:text-lg text-slate-900 tracking-tight truncate">
                    KisaanSathi
                  </span>
                  <span className="hidden xs:inline-block sm:inline-block text-[10px] uppercase font-semibold px-1.5 sm:px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-800 border border-emerald-200">
                    Agri
                  </span>
                </div>
                <p className="text-xs text-slate-500 font-medium hidden md:block">
                  Tripartite Agricultural Exchange
                </p>
              </div>
            </Link>

            {/* Current Role Indicator */}
            {profile && roleConfig && (
              <div className="hidden lg:flex items-center ml-3 pl-3 border-l border-slate-200">
                <span className={`inline-flex items-center px-3 py-1 rounded-lg text-xs font-semibold border ${roleConfig.color}`}>
                  <IconComponent className="w-3.5 h-3.5 mr-1.5" />
                  {roleConfig.label}
                </span>
              </div>
            )}
          </div>

          {/* Right Controls */}
          <div className="flex items-center space-x-1.5 sm:space-x-2.5 shrink-0">
            {/* Compact Mobile Role Pill */}
            {profile && roleConfig && (
              <span className={`lg:hidden inline-flex items-center px-2 py-1 rounded-lg text-[11px] font-bold border ${roleConfig.color}`}>
                <IconComponent className="w-3 h-3 mr-1" />
                {roleConfig.shortLabel}
              </span>
            )}

            {/* Preferred Language Switcher — always accessible on both mobile & desktop */}
            {profile && (
              <div className="flex items-center space-x-1 bg-slate-50 border border-slate-200 px-2 py-1 rounded-xl text-xs">
                <Globe className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                <select
                  aria-label="Preferred Language"
                  value={profile.preferred_language || 'en'}
                  onChange={(e) => handleLanguageChange(e.target.value as PreferredLanguage)}
                  className="bg-transparent text-xs font-semibold text-slate-700 focus:outline-none cursor-pointer"
                >
                  <option value="en">EN</option>
                  <option value="kn">ಕನ್ನಡ</option>
                  <option value="hi">हिन्दी</option>
                  <option value="mr">मराठी</option>
                  <option value="pa">ਪੰਜਾਬੀ</option>
                </select>
              </div>
            )}

            {/* Desktop Controls */}
            {showDemoTools && (
              <div className="relative hidden md:block">
                <button
                  onClick={() => setMenuOpen(!menuOpen)}
                  className="inline-flex items-center px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg border border-slate-300 transition-colors shadow-sm"
                  title="Switch persona for rapid testing without re-login"
                >
                  <span className="w-2 h-2 rounded-full bg-emerald-600 mr-1.5 animate-pulse"></span>
                  <span>Switch Role</span>
                  <ChevronDown className="w-3.5 h-3.5 ml-1 text-slate-500" />
                </button>

                {menuOpen && (
                  <>
                    <div className="fixed inset-0 z-40" onClick={() => setMenuOpen(false)} />
                    <div className="absolute right-0 mt-2 w-56 bg-white rounded-xl shadow-xl border border-slate-200 py-1.5 z-50 text-xs">
                      <div className="px-3 py-1.5 font-semibold text-slate-400 uppercase tracking-wider text-[10px] border-b border-slate-100">
                        Quick Persona Switcher (Demo)
                      </div>
                      <button
                        onClick={() => handleRoleSwitch('farmer')}
                        className={`w-full text-left px-3 py-2 flex items-center space-x-2.5 hover:bg-slate-50 transition-colors ${
                          currentRole === 'farmer' ? 'bg-emerald-50 font-semibold text-emerald-800' : 'text-slate-700'
                        }`}
                      >
                        <Sprout className="w-4 h-4 text-emerald-600" />
                        <div>
                          <div>Farmer (Ramesh Patel)</div>
                          <div className="text-[10px] text-slate-400">Hubballi • 4.8★</div>
                        </div>
                      </button>
                      <button
                        onClick={() => handleRoleSwitch('wholesaler')}
                        className={`w-full text-left px-3 py-2 flex items-center space-x-2.5 hover:bg-slate-50 transition-colors ${
                          currentRole === 'wholesaler' ? 'bg-blue-50 font-semibold text-blue-800' : 'text-slate-700'
                        }`}
                      >
                        <Store className="w-4 h-4 text-blue-600" />
                        <div>
                          <div>Wholesaler (Pooja FreshMart)</div>
                          <div className="text-[10px] text-slate-400">Belagavi APMC • 4.6★</div>
                        </div>
                      </button>
                      <button
                        onClick={() => handleRoleSwitch('transporter')}
                        className={`w-full text-left px-3 py-2 flex items-center space-x-2.5 hover:bg-slate-50 transition-colors ${
                          currentRole === 'transporter' ? 'bg-amber-50 font-semibold text-amber-800' : 'text-slate-700'
                        }`}
                      >
                        <Truck className="w-4 h-4 text-amber-600" />
                        <div>
                          <div>Transporter (Raju Express)</div>
                          <div className="text-[10px] text-slate-400">Dharwad Corridor • 4.9★</div>
                        </div>
                      </button>
                    </div>
                  </>
                )}
              </div>
            )}

            {showDemoTools && (
              <button
                onClick={handleSeed}
                disabled={seeding || cleaning}
                className="hidden md:inline-flex items-center px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:text-emerald-800 hover:bg-emerald-50 rounded-lg border border-slate-200 transition-colors"
                title="Populate realistic seed data (batches, bids, routes)"
              >
                <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${seeding ? 'animate-spin' : ''}`} />
                <span>{seedSuccess ? 'Seeded!' : 'Seed Data'}</span>
              </button>
            )}

            {showDemoTools && (
              <button
                onClick={handleClean}
                disabled={cleaning || seeding}
                className="hidden md:inline-flex items-center px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:text-red-700 hover:bg-red-50 rounded-lg border border-slate-200 transition-colors"
                title="Clean all demo batches, bids, and routes"
              >
                <Trash2 className={`w-3.5 h-3.5 mr-1.5 ${cleaning ? 'animate-spin text-red-600' : ''}`} />
                <span>{cleanSuccess ? 'Cleaned!' : 'Clean Data'}</span>
              </button>
            )}

            {/* User Trust & Completed Deals Badge (compact on mobile, full on desktop) */}
            {profile && (
              <div className="hidden sm:flex items-center space-x-2 bg-slate-50 border border-slate-200 px-3 py-1 rounded-xl">
                <div className="flex items-center text-amber-600 font-semibold text-xs">
                  <Star className="w-3.5 h-3.5 fill-amber-500 mr-1" />
                  {typeof profile.trust_score === 'number' ? profile.trust_score.toFixed(1) : '3.5'}
                </div>
                <span className="text-slate-300">|</span>
                <span className="text-xs text-slate-600">
                  {profile.completed_deals_count || 0} {profile.completed_deals_count === 1 ? 'deal' : 'deals'}
                </span>
                {profile.user_status === 'VERIFIED' ? (
                  <span title="Verified Trader">
                    <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
                  </span>
                ) : (
                  <span className="text-[10px] px-1.5 py-0.2 rounded bg-amber-100 text-amber-800 font-medium">
                    PROVISIONAL
                  </span>
                )}
              </div>
            )}

            {/* Desktop Sign Out */}
            {user && (
              <button
                onClick={handleLogout}
                className="hidden md:flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-red-700 hover:bg-red-50 rounded-lg border border-slate-200 transition-colors"
                title="Sign out of your account"
              >
                <LogOut className="w-3.5 h-3.5" />
                <span>Sign Out</span>
              </button>
            )}

            {/* Mobile Drawer Trigger */}
            {user && (
              <button
                type="button"
                onClick={() => setMobileNavOpen((v) => !v)}
                aria-label={mobileNavOpen ? 'Close navigation menu' : 'Open navigation menu'}
                className="md:hidden p-2 rounded-xl border border-slate-200 text-slate-700 hover:bg-slate-100"
              >
                {mobileNavOpen ? <X className="w-4 h-4" /> : <Menu className="w-4 h-4" />}
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Mobile Dropdown Drawer for Persona Switch, Demo Tools, Trust Badge & Sign Out */}
      {mobileNavOpen && user && (
        <div className="md:hidden border-t border-slate-200 bg-white px-4 py-3 space-y-3 shadow-lg">
          {profile && (
            <div className="flex items-center justify-between p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs">
              <div>
                <div className="font-bold text-slate-900">{profile.name}</div>
                <div className="text-[11px] text-slate-500">
                  {profile.location?.village}, {profile.location?.district} •{' '}
                  {profile.completed_deals_count || 0} deals
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="inline-flex items-center text-amber-600 font-bold">
                  <Star className="w-3.5 h-3.5 fill-amber-500 mr-0.5" />
                  {typeof profile.trust_score === 'number' ? profile.trust_score.toFixed(1) : '3.5'}
                </span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800 font-bold">
                  {profile.user_status}
                </span>
              </div>
            </div>
          )}

          {showDemoTools && (
            <div className="space-y-2">
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                Demo Persona Switcher
              </div>
              <div className="grid grid-cols-3 gap-1.5 text-xs">
                <button
                  type="button"
                  onClick={() => handleRoleSwitch('farmer')}
                  className={`py-2 px-2 rounded-xl border font-semibold flex flex-col items-center gap-1 ${
                    currentRole === 'farmer'
                      ? 'bg-emerald-50 border-emerald-400 text-emerald-800'
                      : 'border-slate-200 text-slate-700'
                  }`}
                >
                  <Sprout className="w-4 h-4" />
                  <span>Farmer</span>
                </button>
                <button
                  type="button"
                  onClick={() => handleRoleSwitch('wholesaler')}
                  className={`py-2 px-2 rounded-xl border font-semibold flex flex-col items-center gap-1 ${
                    currentRole === 'wholesaler'
                      ? 'bg-blue-50 border-blue-400 text-blue-800'
                      : 'border-slate-200 text-slate-700'
                  }`}
                >
                  <Store className="w-4 h-4" />
                  <span>Buyer</span>
                </button>
                <button
                  type="button"
                  onClick={() => handleRoleSwitch('transporter')}
                  className={`py-2 px-2 rounded-xl border font-semibold flex flex-col items-center gap-1 ${
                    currentRole === 'transporter'
                      ? 'bg-amber-50 border-amber-400 text-amber-800'
                      : 'border-slate-200 text-slate-700'
                  }`}
                >
                  <Truck className="w-4 h-4" />
                  <span>Logistics</span>
                </button>
              </div>

              <div className="grid grid-cols-2 gap-2 pt-1">
                <button
                  type="button"
                  onClick={handleSeed}
                  disabled={seeding || cleaning}
                  className="py-2 px-3 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 flex items-center justify-center gap-1.5"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${seeding ? 'animate-spin' : ''}`} />
                  <span>{seedSuccess ? 'Seeded!' : 'Seed Demo'}</span>
                </button>
                <button
                  type="button"
                  onClick={handleClean}
                  disabled={cleaning || seeding}
                  className="py-2 px-3 rounded-xl border border-slate-200 text-xs font-semibold text-red-700 flex items-center justify-center gap-1.5"
                >
                  <Trash2 className={`w-3.5 h-3.5 ${cleaning ? 'animate-spin' : ''}`} />
                  <span>{cleanSuccess ? 'Cleaned!' : 'Clean Demo'}</span>
                </button>
              </div>
            </div>
          )}

          <button
            type="button"
            onClick={handleLogout}
            className="w-full py-2.5 px-4 rounded-xl bg-rose-50 hover:bg-rose-100 border border-rose-200 text-rose-700 text-xs font-bold flex items-center justify-center space-x-2"
          >
            <LogOut className="w-4 h-4" />
            <span>Sign Out</span>
          </button>
        </div>
      )}
    </header>
  );
};
