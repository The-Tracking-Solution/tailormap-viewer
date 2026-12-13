import { describe, test, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/angular';
import { FeatureTypeFormComponent } from './feature-type-form.component';
import { of } from 'rxjs';
import { FeatureSourceModel, FeatureSourceProtocolEnum, FeatureTypeModel } from '@tailormap-admin/admin-api';
import { FeatureSourceService } from '../services/feature-source.service';
import { createMockStore } from '@ngrx/store/testing';
import { catalogStateKey, initialCatalogState } from '../state/catalog.state';
import { ExtendedFeatureSourceModel } from '../models/extended-feature-source.model';
import { CatalogExtendedTypeEnum } from '../models/catalog-extended.model';
import { Store } from '@ngrx/store';
import { provideHttpClient } from '@angular/common/http';
import { AttributeType } from '@tailormap-viewer/api';
import userEvent from '@testing-library/user-event';

const setup = async (wfsUrl?: string, jdbc = false) => {
  const featureSourceService = {
    updateFeatureSource$: vi.fn(() => of({})),
    updateFeatureType$: vi.fn(() => of({})),
  };
  const featureTypeModel: FeatureTypeModel = {
    attributes: [
      { id: 'id', name: 'id', type: AttributeType.STRING },
      { id: 'geom', name: 'geom', type: AttributeType.GEOMETRY },
    ],
    defaultGeometryAttribute: null,
    primaryKeyAttribute: null,
    settings: {
      attributeSettings: {},
    },
    id: '1_ft_1',
    name: 'ft_1',
    title: 'some table',
  };
  const featureSources: ExtendedFeatureSourceModel[] = wfsUrl || jdbc ? [{
    id: '1',
    type: CatalogExtendedTypeEnum.FEATURE_SOURCE_TYPE,
    title: jdbc ? 'Some database' : 'Some WFS',
    protocol: jdbc ? FeatureSourceProtocolEnum.JDBC : FeatureSourceProtocolEnum.WFS,
    catalogNodeId: 'node-1',
    featureTypesIds: ['1_ft_1'],
    featureTypeOriginalIds: ['1_ft_1'],
  }] : [];
  const draftFeatureSource: FeatureSourceModel | null = wfsUrl ? {
    id: '1',
    type: 'feature-source',
    title: 'Some WFS',
    protocol: FeatureSourceProtocolEnum.WFS,
    url: wfsUrl,
    featureTypes: [featureTypeModel],
  } : null;
  const mockStore = createMockStore({
    initialState: { [catalogStateKey]: { ...initialCatalogState, featureSources, draftFeatureSource } },
  });
  const { fixture } = await render(FeatureTypeFormComponent, {
    imports: [],
    inputs: {
      featureType: featureTypeModel,
    },
    providers: [
      { provide: FeatureSourceService, useValue: featureSourceService },
      { provide: Store, useValue: mockStore },
      provideHttpClient(),
    ],
  });
  return { fixture, featureSourceService, featureTypeModel };
};

describe('FeatureTypeFormComponent', () => {

  test('should render', async () => {
    await setup();
    expect(await screen.findByText('Details for feature type some table')).toBeInTheDocument();
  });

  test('should warn for a WFS version other than 2.0.0', async () => {
    await setup('https://example.com/wfs?service=WFS&VERSION=1.1.0');
    expect(await screen.findByText(/Only WFS version 2\.0\.0 is supported/)).toBeInTheDocument();
  });

  test('should not warn for WFS 2.0.0', async () => {
    await setup('https://example.com/wfs?service=WFS&VERSION=2.0.0');
    expect(await screen.findByText(/not editable because editing is only supported for JDBC/)).toBeInTheDocument();
    expect(screen.queryByText(/Only WFS version 2\.0\.0 is supported/)).not.toBeInTheDocument();
  });


  test('saves presentation and aliases together without losing other catalog settings', async () => {
    const { fixture, featureTypeModel, featureSourceService } = await setup();
    featureTypeModel.settings.attributeSettings = { camera: { title: 'Original', displayType: 'video' } };
    const component = fixture.componentInstance;
    component.attributeDisplayChanged(featureTypeModel.settings, { attribute: 'camera', displayType: 'text' });
    component.aliasesChanged(featureTypeModel.settings, [{ attribute: 'camera', alias: 'Renamed' }]);
    component.save(featureTypeModel);
    expect(featureSourceService.updateFeatureType$).toHaveBeenLastCalledWith('1_ft_1', expect.objectContaining({
      settings: expect.objectContaining({ attributeSettings: { camera: { title: 'Renamed', displayType: 'text' } } }),
    }));
    expect(featureTypeModel.settings.attributeSettings['camera']).toEqual({ title: 'Original', displayType: 'video' });
  });

  test('should offer a primary key attribute for a JDBC feature type without primary key', async () => {
    await setup(undefined, true);
    expect(await screen.findByText('This feature type does not have a primary key.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('combobox', { name: 'Primary key attribute' }));
    expect(await screen.findByRole('option', { name: 'id' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'geom' })).not.toBeInTheDocument();
  });

});
