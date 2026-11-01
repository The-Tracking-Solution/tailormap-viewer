import { describe, beforeEach, afterEach, test, expect, vi } from 'vitest';
import { render } from '@testing-library/angular';
import { FeatureInfoComponent } from './feature-info.component';
import { Store } from '@ngrx/store';
import { EMPTY, finalize, of, Subject } from 'rxjs';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { getMapServiceMock } from '../../../test-helpers/map-service.mock';
import { FeatureInfoService } from '../feature-info.service';
import { AuthenticatedUserTestHelper } from '../../../test-helpers/authenticated-user-test.helper';
import { getAppLayerModel, TAILORMAP_API_V1_SERVICE, TailormapApiV1MockService } from '@tailormap-viewer/api';
import { selectIn3dView, selectVisibleLayersWithAttributes } from '../../../map/state/map.selectors';
import { featureInfoLoaded } from '../state/feature-info.actions';
import { FeatureInfoResponseModel, emptyFeaturesResponse } from '../models/feature-info-response.model';
import { ApplicationLayerRefreshService } from '../../../map/services/application-layer-refresh.service';
import { FeatureUpdatedService } from '../../../services';
import { selectCurrentlySelectedFeature, selectFeatureInfoDialogVisible } from '../state/feature-info.selectors';
import { FeatureInfoModel } from '../models';

const setup = async (options?: {
  selectedFeature?: FeatureInfoModel | null;
  dialogVisible?: boolean;
  returnError?: boolean;
}) => {
  const mapServiceMock = getMapServiceMock(tool => ({
    id: tool,
    mapClick$: EMPTY,
  }));
  const mockDispatch = vi.fn();
  const layerRefreshed = new Subject<string>();
  const updateSingleFeature = vi.fn();
  const selectedFeature = options?.selectedFeature ?? null;
  const dialogVisible = options?.dialogVisible ?? false;
  const mockSelect = vi.fn(selector => {
    if (selector === selectCurrentlySelectedFeature) {
      return of(selectedFeature);
    }
    if (selector === selectFeatureInfoDialogVisible) {
      return of(dialogVisible);
    }
    return of('POINT(1 2)');
  });
  await render(FeatureInfoComponent, {
    schemas: [CUSTOM_ELEMENTS_SCHEMA],
    providers: [
      AuthenticatedUserTestHelper.provideAuthenticatedUserService(false, []),
      { provide: TAILORMAP_API_V1_SERVICE, useClass: TailormapApiV1MockService },
    ],
    componentProviders: [
      mapServiceMock.provider,
      {
        provide: Store,
        useValue: {
          select: mockSelect,
          selectSignal: () => () => false,
          dispatch: mockDispatch,
          pipe: () => options?.returnError
            ? of({ error: 'error', errorMessage: 'Test error' })
            : of(null),
        },
      },
      {
        provide: FeatureInfoService,
        useValue: {
          fetchFeatures$: vi.fn(() => of(null)),
          getFeatureInfoFromApi$: vi.fn(() => []),
          getWmsGetFeatureInfo$: vi.fn(() => []),
          updateSingleFeature,
        },
      },
      {
        provide: FeatureUpdatedService,
        useValue: {
          featureUpdated$: EMPTY,
        },
      },
      {
        provide: ApplicationLayerRefreshService,
        useValue: {
          layerRefreshed$: layerRefreshed.asObservable(),
        },
      },
    ],
  });
  return { mapServiceMock, mockDispatch, mockSelect, layerRefreshed, updateSingleFeature };
};

describe('FeatureInfoComponent', () => {

  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  test('should render', async () => {
    const { mapServiceMock, mockSelect } = await setup();
    expect(mapServiceMock.mapService.createTool$).toHaveBeenCalled();
    const highlightArgs = Array.from(mapServiceMock.mapService.renderFeatures$.mock.calls[0]);
    expect(highlightArgs.length).toEqual(3);
    expect(highlightArgs[0]).toEqual('feature-info-highlight-layer');
    expect(mockSelect).toHaveBeenCalled();
  });

  test('should refresh the selected feature when its layer auto refreshes', async () => {
    const selectedFeature: FeatureInfoModel = {
      __fid: 'vehicles.1',
      layer: getAppLayerModel({ id: 'vehicles', hasAttributes: true }),
      sortedAttributes: [],
      sortedAttachmentsByAttribute: [],
      attachmentCount: 0,
      geometry: 'POINT(1 2)',
    };
    const { layerRefreshed, updateSingleFeature } = await setup({
      selectedFeature,
      dialogVisible: true,
    });

    layerRefreshed.next('vehicles');

    expect(updateSingleFeature).toHaveBeenCalledWith('vehicles.1', 'vehicles');
  });

  test('should not refresh selected feature info for another layer', async () => {
    const selectedFeature: FeatureInfoModel = {
      __fid: 'vehicles.1',
      layer: getAppLayerModel({ id: 'vehicles', hasAttributes: true }),
      sortedAttributes: [],
      sortedAttachmentsByAttribute: [],
      attachmentCount: 0,
      geometry: 'POINT(1 2)',
    };
    const { layerRefreshed, updateSingleFeature } = await setup({
      selectedFeature,
      dialogVisible: true,
    });

    layerRefreshed.next('stations');

    expect(updateSingleFeature).not.toHaveBeenCalled();
  });

  test('should not refresh selected feature info when the dialog is closed', async () => {
    const selectedFeature: FeatureInfoModel = {
      __fid: 'vehicles.1',
      layer: getAppLayerModel({ id: 'vehicles', hasAttributes: true }),
      sortedAttributes: [],
      sortedAttachmentsByAttribute: [],
      attachmentCount: 0,
      geometry: 'POINT(1 2)',
    };
    const { layerRefreshed, updateSingleFeature } = await setup({
      selectedFeature,
      dialogVisible: false,
    });

    layerRefreshed.next('vehicles');

    expect(updateSingleFeature).not.toHaveBeenCalled();
  });

  test('should not refresh WMS-only feature info through the features API', async () => {
    const selectedFeature: FeatureInfoModel = {
      __fid: 'vehicles.1',
      layer: getAppLayerModel({ id: 'vehicles', hasAttributes: false }),
      sortedAttributes: [],
      sortedAttachmentsByAttribute: [],
      attachmentCount: 0,
      geometry: 'POINT(1 2)',
    };
    const { layerRefreshed, updateSingleFeature } = await setup({
      selectedFeature,
      dialogVisible: true,
    });

    layerRefreshed.next('vehicles');

    expect(updateSingleFeature).not.toHaveBeenCalled();
  });

});

describe('FeatureInfoComponent map clicks', () => {

  type MapClick = { mapCoordinates: [number, number]; mouseCoordinates: [number, number] };

  /** Each fetchFeatures$ call returns a subject the test resolves itself; records which clicks had their requests cancelled. */
  const setupClicks = async (hasLayers = () => true, hasDataSourceLayers = () => false) => {
    const mapClick$ = new Subject<MapClick>();
    const mapServiceMock = getMapServiceMock(tool => ({ id: tool, mapClick$ }));
    const responses: Array<Subject<FeatureInfoResponseModel>> = [];
    const cancelled: number[] = [];
    const fetchFeatures$ = vi.fn(() => {
      const idx = responses.length;
      const response = new Subject<FeatureInfoResponseModel>();
      responses.push(response);
      return response.pipe(finalize(() => {
        if (!response.closed) {
          cancelled.push(idx);
        }
      }));
    });
    const mockDispatch = vi.fn();
    await render(FeatureInfoComponent, {
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
      providers: [
        AuthenticatedUserTestHelper.provideAuthenticatedUserService(false, []),
        { provide: TAILORMAP_API_V1_SERVICE, useClass: TailormapApiV1MockService },
      ],
      componentProviders: [
        mapServiceMock.provider,
        {
          provide: ApplicationLayerRefreshService,
          useValue: { layerRefreshed$: EMPTY },
        },
        {
          provide: FeatureUpdatedService,
          useValue: { featureUpdated$: EMPTY },
        },
        {
          provide: Store,
          useValue: {
            select: vi.fn(selector => {
              if (selector === selectCurrentlySelectedFeature) {
                return of(null);
              }
              if (selector === selectFeatureInfoDialogVisible) {
                return of(false);
              }
              if (selector === selectIn3dView) {
                return of(false);
              }
              if (selector === selectVisibleLayersWithAttributes) {
                return of(hasLayers() ? [{ id: '1' }] : []);
              }
              return of([]);
            }),
            selectSignal: () => () => false,
            dispatch: mockDispatch,
          },
        },
        {
          provide: FeatureInfoService,
          useValue: {
            fetchFeatures$,
            getFeatureInfoDataSourceLayers$: () => of(hasDataSourceLayers() ? [{ id: 'ds-1' }] : []),
          },
        },
      ],
    });
    const click = (x: number) => mapClick$.next({ mapCoordinates: [ x, x ], mouseCoordinates: [ x, x ] });
    const respond = (idx: number, layerId: string) => {
      responses[idx].next({ ...emptyFeaturesResponse, layerId });
      responses[idx].complete();
    };
    return { click, respond, fetchFeatures$, cancelled, mockDispatch };
  };

  test('cancels the requests of the previous click', async () => {
    const { click, respond, fetchFeatures$, cancelled, mockDispatch } = await setupClicks();
    click(1);
    click(2);
    click(3);
    expect(fetchFeatures$).toHaveBeenCalledTimes(3);
    expect(fetchFeatures$).toHaveBeenLastCalledWith([ 3, 3 ], [ 3, 3 ], undefined, undefined);
    expect(cancelled).toEqual([ 0, 1 ]);
    respond(2, 'layer-3');
    expect(mockDispatch).toHaveBeenCalledTimes(1);
    expect(mockDispatch).toHaveBeenCalledWith(featureInfoLoaded({ featureInfo: { ...emptyFeaturesResponse, layerId: 'layer-3' } }));
  });

  test('does not cancel the requests of the previous click for a click without layers to query', async () => {
    let hasLayers = true;
    const { click, respond, fetchFeatures$, cancelled, mockDispatch } = await setupClicks(() => hasLayers);
    click(1);
    hasLayers = false;
    click(2);
    expect(fetchFeatures$).toHaveBeenCalledTimes(1);
    expect(cancelled).toEqual([]);
    respond(0, 'layer-1');
    expect(mockDispatch).toHaveBeenCalledWith(featureInfoLoaded({ featureInfo: { ...emptyFeaturesResponse, layerId: 'layer-1' } }));
  });

  test('queries when only data source layers are visible', async () => {
    const { click, fetchFeatures$ } = await setupClicks(() => false, () => true);
    click(1);
    expect(fetchFeatures$).toHaveBeenCalledTimes(1);
  });

});
