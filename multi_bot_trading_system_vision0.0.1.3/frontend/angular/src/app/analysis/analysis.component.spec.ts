import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { vi } from 'vitest';

import { ApiService } from '../shared/services/api.service';
import { AnalysisComponent } from './analysis.component';

describe('AnalysisComponent RSI divergence strategy', () => {
  const apiServiceMock = {
    getAnalyzerCatalog: vi.fn(() => of({ indicators: [], patterns: [], strategies: [] })),
    getAnalyzerMetadata: vi.fn(),
    runAnalysis: vi.fn(),
  };

  beforeEach(async () => {
    apiServiceMock.getAnalyzerCatalog.mockClear();
    apiServiceMock.getAnalyzerMetadata.mockClear();
    apiServiceMock.runAnalysis.mockClear();

    await TestBed.configureTestingModule({
      imports: [AnalysisComponent],
      providers: [{ provide: ApiService, useValue: apiServiceMock }],
    }).compileComponents();
  });

  it('lists RSI divergence under strategies and enables the chart overlay on selection', () => {
    const fixture = TestBed.createComponent(AnalysisComponent);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const strategy = component
      .getAnalyzers('strategies')
      .find((analyzer) => analyzer.id === 'strategy.rsi_divergence');
    const selectionChange = vi.spyOn(component.divergenceSelectionChange, 'emit');

    expect(strategy?.name).toBe('RSI Divergence');
    expect(strategy?.category).toBe('strategy');

    component.toggleAnalyzer(strategy!);

    expect(selectionChange).toHaveBeenLastCalledWith(true);
    expect(apiServiceMock.getAnalyzerMetadata).not.toHaveBeenCalled();
  });

  it('runs locally without sending the frontend-only strategy to the backend', () => {
    const fixture = TestBed.createComponent(AnalysisComponent);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const strategy = component
      .getAnalyzers('strategies')
      .find((analyzer) => analyzer.id === 'strategy.rsi_divergence');
    component.toggleAnalyzer(strategy!);

    component.runAnalysis();

    expect(apiServiceMock.runAnalysis).not.toHaveBeenCalled();
    expect(component.analysisResults['strategy.rsi_divergence']?.status).toBe('no_signal');
  });
});
