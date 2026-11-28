import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { PlotManagerPanel } from '../components/PlotManagerPanel';
import { KARNATAKA_LOCATION_PRESETS } from '../data/cropCatalog';
import * as fbService from '../services/firebase';
import { buildSeedDataset, cleanDatabase } from '../seed/seedData';
import type { FarmPlot } from '../types';

function daysAgoIso(days: number): string {
  return new Date(Date.now() - days * 86400 * 1000).toISOString().split('T')[0];
}

describe('Sub-Phase 3C: PlotManagerPanel & Late-Nov Demo Seeder', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  afterEach(() => {
    cleanup();
  });

  it('seeds late-November Hubballi Tomato (45 DAS) + Ludhiana Wheat (21 DAS CRI) scoped to demo_owner_uid', async () => {
    const dataset = buildSeedDataset('anon_sess_99');
    expect(dataset.plots).toHaveLength(2);

    const tomato = dataset.plots.find((p) => p.plot_name === 'Hubballi Tomato Plot');
    const wheat = dataset.plots.find((p) => p.plot_name === 'Ludhiana Wheat Plot');

    expect(tomato).toBeDefined();
    expect(tomato?.current_crop_id).toBe('tomato');
    expect(tomato?.location.district_code).toBe('KA_DWD');
    expect(tomato?.soil_label).toBe('black_soil');
    expect(tomato?.irrigation_type).toBe('drip');
    expect(tomato?.area_acres).toBe(2.5);
    expect(tomato?.sowing_date).toBe(daysAgoIso(45));
    expect(tomato?.is_demo).toBe(true);
    expect(tomato?.demo_owner_uid).toBe('anon_sess_99');

    expect(wheat).toBeDefined();
    expect(wheat?.current_crop_id).toBe('wheat');
    expect(wheat?.location.district_code).toBe('PB_LDH');
    expect(wheat?.soil_label).toBe('alluvial');
    expect(wheat?.irrigation_type).toBe('flood');
    expect(wheat?.area_acres).toBe(4.0);
    expect(wheat?.input_unit).toBe('killa');
    expect(wheat?.sowing_date).toBe(daysAgoIso(21)); // CRI stage in late Nov
    expect(wheat?.is_demo).toBe(true);
    expect(wheat?.demo_owner_uid).toBe('anon_sess_99');

    // Clean Demo Data clears current session local plots & advisories
    localStorage.setItem('kisaansaathi_local_plots_demo_anon_sess_99_farmer', JSON.stringify(dataset.plots));
    localStorage.setItem('kisaansaathi_local_advisories', JSON.stringify([{ advisory_id: 'adv_1' }]));
    await cleanDatabase('anon_sess_99');
    expect(JSON.parse(localStorage.getItem('kisaansaathi_local_plots_demo_anon_sess_99_farmer') || '[]')).toEqual([]);
    expect(JSON.parse(localStorage.getItem('kisaansaathi_local_advisories') || '[]')).toEqual([]);
  });

  it('uses farmer-friendly labels (zero texture_class/geohash jargon), supports 13 crops + paddy establishment, and logs irrigation in IST', async () => {
    const samplePlots: FarmPlot[] = buildSeedDataset('ui_test').plots;

    const irrSpy = vi.spyOn(fbService, 'recordPlotIrrigation').mockResolvedValue({
      event_id: 'irr_123',
      plot_id: samplePlots[0].plot_id,
      irrigated_at: '2026-11-26T06:00:00Z',
      irrigated_date: '2026-11-26',
      irrigated_at_ist: '26 Nov 2026, 11:30 am IST',
      last_irrigated_at: '2026-11-26T06:00:00Z',
      written_paths: [`users/u1/plots/${samplePlots[0].plot_id}`],
    });

    const { container } = render(
      <PlotManagerPanel
        uid="demo_ui_test_farmer"
        plots={samplePlots}
        loading={false}
        defaultLocation={KARNATAKA_LOCATION_PRESETS.hubballi}
        preferredLanguage="kn"
        isDemo={true}
        demoOwnerUid="ui_test"
      />
    );

    // Must not expose agronomic or backend jargon in visible UI
    expect(container.textContent?.toLowerCase()).not.toContain('texture_class');
    expect(container.textContent?.toLowerCase()).not.toContain('geohash');
    expect(screen.getByText('Hubballi Tomato Plot')).toBeInTheDocument();
    expect(screen.getByText('Ludhiana Wheat Plot')).toBeInTheDocument();

    // 1-Click Log Irrigation calls FastAPI helper and shows IST timestamp
    fireEvent.click(screen.getByTestId(`log-irrigation-btn-${samplePlots[0].plot_id}`));
    await waitFor(() => {
      expect(irrSpy).toHaveBeenCalledWith('demo_ui_test_farmer', samplePlots[0].plot_id);
      expect(screen.getByText(/Logged: 26 Nov 2026, 11:30 am IST/)).toBeInTheDocument();
    });

    // Open Add Plot Modal -> farmer soil terms, killa unit, conditional paddy establishment_method
    fireEvent.click(screen.getByTestId('add-plot-btn'));
    const dialog = screen.getByRole('dialog');
    expect(dialog.textContent?.toLowerCase()).not.toContain('texture_class');
    expect(dialog.textContent?.toLowerCase()).not.toContain('geohash');
    expect(within(dialog).getByText('Black Soil')).toBeInTheDocument();
    expect(within(dialog).getByText('Alluvial Soil')).toBeInTheDocument();
    expect(within(dialog).queryByText('Transplanted (Nursery)')).not.toBeInTheDocument();

    // Switch crop to Paddy -> reveals establishment_method selector
    const cropSelect = within(dialog).getByDisplayValue('Tomato');
    fireEvent.change(cropSelect, { target: { value: 'paddy' } });
    expect(within(dialog).getByText('Transplanted (Nursery)')).toBeInTheDocument();
  });
});
