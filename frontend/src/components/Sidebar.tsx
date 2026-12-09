import React from 'react';
import { NavLink } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import {
  LayoutDashboard,
  Users,
  UserPlus,
  AlertTriangle,
  BookOpen,
  Sliders,
  History,
  X
} from 'lucide-react';

interface SidebarProps {
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({ mobileOpen = false, onCloseMobile }) => {
  const { currentUser } = useAuth();
  if (!currentUser) return null;

  const navItems = [
    {
      to: '/',
      label: 'Clinical Overview',
      icon: LayoutDashboard,
      roles: ['CLINICIAN', 'ADMIN'],
    },
    {
      to: '/patients',
      label: 'Patients & 360 View',
      icon: Users,
      roles: ['CLINICIAN', 'ADMIN'],
    },
    {
      to: '/onboard',
      label: 'Discharge Onboarding',
      icon: UserPlus,
      roles: ['CLINICIAN', 'ADMIN'],
    },
    {
      to: '/alerts',
      label: 'Alerts & Triage SLA',
      icon: AlertTriangle,
      roles: ['CLINICIAN', 'ADMIN'],
    },
    {
      to: '/rules',
      label: 'Clinical Rules Engine',
      icon: Sliders,
      roles: ['CLINICIAN', 'ADMIN'],
    },
    {
      to: '/knowledge',
      label: 'Approved Knowledge',
      icon: BookOpen,
      roles: ['CLINICIAN', 'ADMIN'],
    },
    {
      to: '/audit',
      label: 'Clinical Audit & Journey',
      icon: History,
      roles: ['CLINICIAN', 'ADMIN'],
    },
  ];

  const visibleItems = navItems.filter((item) => item.roles.includes(currentUser.role));

  const sidebarContent = (
    <aside className="w-64 bg-slate-900 text-slate-300 h-full md:min-h-[calc(100vh-4rem)] flex flex-col justify-between p-4 shrink-0">
      <div className="space-y-6">
        <div>
          <div className="flex items-center justify-between px-3 mb-2">
            <p className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
              Clinical Workstation
            </p>
            {onCloseMobile && (
              <button
                type="button"
                onClick={onCloseMobile}
                aria-label="Close navigation menu"
                className="md:hidden p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
              >
                <X className="w-4 h-4" />
              </button>
            )}
          </div>
          <nav className="space-y-1">
            {visibleItems.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.to === '/'}
                  onClick={() => onCloseMobile?.()}
                  className={({ isActive }) =>
                    `flex items-center space-x-3 px-3 py-2.5 rounded-xl text-xs font-semibold transition-colors ${
                      isActive
                        ? 'bg-indigo-600 text-white shadow-xs'
                        : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                    }`
                  }
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  <span>{item.label}</span>
                </NavLink>
              );
            })}
          </nav>
        </div>
      </div>

      {/* Facility Footer */}
      <div className="pt-4 border-t border-slate-800 text-xs text-slate-400">
        <p className="font-semibold text-slate-300">Apex Heart & Recovery</p>
        <p className="text-[10px] text-slate-500">Hospital Cardiology Network</p>
      </div>
    </aside>
  );

  return (
    <>
      {/* Desktop persistent sidebar */}
      <div className="hidden md:flex shrink-0">{sidebarContent}</div>

      {/* Mobile / narrow-screen slide-over drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden" role="dialog" aria-modal="true">
          <div
            className="fixed inset-0 bg-slate-900/60 backdrop-blur-2xs"
            onClick={() => onCloseMobile?.()}
          />
          <div className="relative z-10 h-full">{sidebarContent}</div>
        </div>
      )}
    </>
  );
};
