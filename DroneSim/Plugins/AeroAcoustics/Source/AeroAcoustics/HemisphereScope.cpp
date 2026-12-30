#include "AcousticBenchmark.h"

#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/World.h"

namespace
{
constexpr float ViewportSplit = 0.72f;
constexpr double RadarRadiusCm = 140000.;
constexpr double CoverageRadiusCm = 55000.;

struct FRangeRing
{
    double RadiusCm;
    const TCHAR* Label;
};

const FRangeRing RangeRings[] = {
    {RadarRadiusCm, TEXT("1.4km")},
    {100000, TEXT("1.0km")},
    {60000, TEXT("600m")},
    {30000, TEXT("300m")},
    {10000, TEXT("100m")}
};

const FLinearColor NodeColors[] = {
    {.49f, .90f, 1}, {.86f, .70f, 1}, {.55f, .89f, .62f}, {1, .69f, .47f},
    {.51f, .76f, 1}, {1, .65f, .79f}, {.81f, .91f, .56f}
};

const TCHAR* NodeNames[] = {TEXT("C"), TEXT("N1"), TEXT("N2"), TEXT("N3"), TEXT("N4"), TEXT("N5"), TEXT("N6")};

const FVector PerimeterCm[] = {
    {-3526,1947,0}, {-5615,-228,0}, {-1089,-5036,0}, {695,-5029,0},
    {2033,-3342,0}, {2575,-3081,0}, {3344,-2668,0}, {3864,-2481,0},
    {5048,-1508,0}, {5594,878,0}, {2502,4852,0}, {-222,5012,0},
    {-2132,3113,0}, {-2710,2737,0}
};

const TCHAR* ClassShortNames[4] = {
    TEXT("QUAD-UAV"),
    TEXT("FIXED-UAV"),
    TEXT("HEAVY-HELI"),
    TEXT("CLUTTER")
};

const FLinearColor ClassBarColors[4] = {
    {.36f, .96f, .76f, 1.f},
    {.38f, .88f, 1.00f, 1.f},
    {1.00f, .74f, .30f, 1.f},
    {1.00f, .42f, .22f, 1.f}
};

FVector ScopeDirection(double Azimuth, double Elevation)
{
    return FRotator(Elevation, -Azimuth, 0).Vector();
}

FString ShortNodeClass(const FString& Raw, bool bKorean)
{
    if (Raw == TEXT("Ambient_Clutter")) return bKorean ? TEXT("소음") : TEXT("CLUT");
    if (Raw == TEXT("FixedWing_UAV")) return bKorean ? TEXT("고정익") : TEXT("FIXD");
    if (Raw == TEXT("Helicopter_Heavy")) return bKorean ? TEXT("헬기") : TEXT("HELI");
    if (Raw == TEXT("Quadcopter_Small")) return bKorean ? TEXT("쿼드") : TEXT("QUAD");
    return TEXT("--");
}
}

float ABenchmarkHUD::ViewportWidth() const
{
    return Canvas ? FMath::FloorToFloat(Canvas->ClipX * ViewportSplit) : 920.f;
}

FBox2D ABenchmarkHUD::SidebarBounds() const
{
    const float Left = ViewportWidth();
    return FBox2D(FVector2D(Left, 0.f), FVector2D(Canvas->ClipX, Canvas->ClipY));
}

void ABenchmarkHUD::DrawAerialNodes(float S, bool bFresh)
{
    const float ViewW = ViewportWidth();
    for (int32 I = 0; bNetworkReady && I < 7; ++I)
    {
        const FVector Aim = NetworkHeads[I]->GetActorQuat().RotateVector(FVector(0, -1, 0));
        FVector2D At, Tip;
        if (!PlayerOwner->ProjectWorldLocationToScreen(NetworkOrigins[I], At)
            || !PlayerOwner->ProjectWorldLocationToScreen(NetworkOrigins[I] + 9000 * Aim, Tip)) continue;
        if (At.X >= ViewW - 4.f) continue;
        Tip.X = FMath::Min(float(Tip.X), ViewW - 3.f);
        const bool bTracking = bFresh && NetworkInlier[I];
        FLinearColor Color = NodeColors[I];
        Color.A = bTracking ? 1.f : .8f;
        DrawLine(At.X, At.Y, Tip.X, Tip.Y, Color, (bTracking ? 2.2f : 1.1f) * S);
        DrawRect(Color, At.X - 2.5f*S, At.Y - 2.5f*S, 5*S, 5*S);
        if (At.X + 28*S < ViewW)
            DrawHudText(NodeNames[I], Color, At.X + 6*S, At.Y - 17*S, S * 1.22f);
    }

    for (int32 I = 0; I < PassFixes.Num(); ++I)
    {
        FVector2D At;
        if (!PlayerOwner->ProjectWorldLocationToScreen(PassFixes[I], At) || At.X >= ViewW - 4.f) continue;
        const bool bCurrent = bFresh && bNetworkLocated && I == PassFixes.Num() - 1;
        const FLinearColor White(1, 1, 1, bCurrent ? 1.f : .6f);
        const float R = (bCurrent ? 9 : 4) * S;
        DrawLine(At.X - R, At.Y, FMath::Min(float(At.X + R), ViewW - 2.f), At.Y, White, (bCurrent ? 2.4f : 1.4f) * S);
        DrawLine(At.X, At.Y - R, At.X, At.Y + R, White, (bCurrent ? 2.4f : 1.4f) * S);
        if (bCurrent)
        {
            const FString FixBadge = FormatAiBadge(HudText(TEXT("3D FIX"), TEXT("3D 위치 확인")));
            const float PillW = 214.f * S;
            const float PillX = FMath::Clamp(float(At.X - PillW * 0.5f), 6.f * S, FMath::Max(6.f * S, ViewW - PillW - 8.f * S));
            DrawRect(FLinearColor(.010f, .022f, .035f, .90f), PillX, At.Y - 30*S, PillW, 19*S);
            DrawHudText(FixBadge, GetAiClassColor(), PillX + 6*S, At.Y - 28*S, S * 1.16f);
        }
    }
}

void ABenchmarkHUD::DrawSidebar(float Scale, bool bFresh)
{
    if (!Drone || !Canvas) return;
    const FBox2D Bounds = SidebarBounds();
    const float SideX = Bounds.Min.X;
    const float SideW = Bounds.GetSize().X;
    const float SideH = Bounds.GetSize().Y;

    // Virtual 380 x 760 tactical sidebar coordinate grid (1:2 aspect matches 28% x 100% of 16:9 within 0.4%)
    const float SX = SideW / 380.f;
    const float SY = SideH / 760.f;
    const float SF = FMath::Min(SX, SY);

    const FLinearColor BgDark(.009f, .016f, .025f, .985f);
    const FLinearColor HeaderBg(.016f, .030f, .046f, .99f);
    const FLinearColor DockLine(.22f, .50f, .62f, .96f);
    const FLinearColor Border(.18f, .38f, .48f, .78f);
    const FLinearColor TextMain(.88f, .95f, .99f, 1.f);
    const FLinearColor Subtle(.56f, .72f, .80f, 1.f);
    const FLinearColor ActiveAccent = GetAiClassColor();

    // Opaque full-height right sidebar background + left docking divider
    DrawRect(BgDark, SideX, 0.f, SideW, SideH);
    DrawRect(HeaderBg, SideX, 0.f, SideW, 56.f * SY);
    DrawLine(SideX, 0.f, SideX, SideH, DockLine, FMath::Max(1.8f, 2.0f * SF));

    auto SLine = [&](float X0, float Y0, float X1, float Y1, FLinearColor Col, float Thick = 1.f)
    {
        DrawLine(SideX + X0 * SX, Y0 * SY, SideX + X1 * SX, Y1 * SY, Col, Thick * SF);
    };
    auto SRect = [&](float X0, float Y0, float W0, float H0, FLinearColor Col)
    {
        DrawRect(Col, SideX + X0 * SX, Y0 * SY, W0 * SX, H0 * SY);
    };
    auto SLabel = [&](const FString& Str, float X0, float Y0, FLinearColor Col, float FScale = 0.92f)
    {
        DrawHudText(Str, Col, SideX + X0 * SX, Y0 * SY, SF * FScale);
    };

    // Top-left sidebar title + Top-right 3-mode Tab Bar ([1: SPLIT] [2: RADAR] [3: SIGNAL])
    SLabel(HudText(TEXT("AEROSELD C2"), TEXT("음향 관제")), 12.f, 9.f, TextMain, 1.04f);

    const TCHAR* TabNames[3] = {HudText(TEXT("1:SPLIT"), TEXT("1:분할")), HudText(TEXT("2:RADAR"), TEXT("2:레이더")), HudText(TEXT("3:SIGNAL"), TEXT("3:신호"))};
    const float TabStart = 128.f;
    const float TabW = 77.f;
    const float TabGap = 4.f;
    for (int32 T = 0; T < 3; ++T)
    {
        const float TX = TabStart + T * (TabW + TabGap);
        const float TY = 6.f;
        const float TH = 22.f;
        const bool bSel = (SidebarTab == T);
        TabHitBoxes[T] = FBox2D(
            FVector2D(SideX + TX * SX, TY * SY),
            FVector2D(SideX + (TX + TabW) * SX, (TY + TH) * SY)
        );
        SRect(TX, TY, TabW, TH, bSel ? FLinearColor(.08f, .27f, .35f, .98f) : FLinearColor(.022f, .042f, .062f, .95f));
        SLine(TX, TY, TX + TabW, TY, bSel ? ActiveAccent : Border, 1.f);
        SLine(TX, TY, TX, TY + TH, Border, 1.f);
        SLine(TX + TabW, TY, TX + TabW, TY + TH, Border, 1.f);
        SLine(TX, TY + TH, TX + TabW, TY + TH, bSel ? ActiveAccent : Border, bSel ? 2.2f : 1.f);
        SLabel(FString::Printf(TEXT("[%s]"), TabNames[T]), TX + 5.f, TY + 4.f, bSel ? FLinearColor::White : Subtle, 0.82f);
    }

    // Sub-header live AI verdict & key legend
    const TCHAR* VerdictSuffix = bIsClutter ? HudText(TEXT("REJECTED"), TEXT("제외"))
        : ((bNetworkLocated || bLocated) ? HudText(TEXT("3D FIX"), TEXT("3D 위치 확인")) : HudText(TEXT("DOA TRACK"), TEXT("방향 추적")));
    const FString VerdictStr = (bFresh && bHasAiPrediction)
        ? FormatAiBadge(VerdictSuffix)
        : FString(HudText(TEXT("[WAITING FOR 5Hz BRIDGE]"), TEXT("연결 대기 중")));
    SLabel(VerdictStr, 12.f, 34.f, (bFresh && bHasAiPrediction) ? ActiveAccent : Subtle, 0.96f);
    SLabel(HudText(TEXT("Tab: mode  L: KO"), TEXT("Tab: 모드  L: EN")), 260.f, 35.f, Subtle, 0.78f);
    SLine(0.f, 56.f, 380.f, 56.f, Border, 1.2f);

    if (SidebarTab == 0) // [1: SPLIT] Upper 7-Node Radar + Lower XAI Telemetry
    {
        DrawRadarWidget(SideX, 58.f * SY, SX, SY, 320.f, bFresh, true);
        SLine(8.f, 380.f, 372.f, 380.f, DockLine, 1.2f);
        DrawXaiWidgets(SideX, 384.f * SY, SX, SY, bFresh, true);
    }
    else if (SidebarTab == 1) // [2: RADAR] Expanded Radar + Spatial Readout
    {
        DrawRadarWidget(SideX, 58.f * SY, SX, SY, 520.f, bFresh, false);
        SLine(8.f, 582.f, 372.f, 582.f, DockLine, 1.2f);

        const FVector Source = Drone->GetActorLocation();
        SLabel(HudText(TEXT("SPATIAL TRIANGULATION TELEMETRY"), TEXT("위치 추정 정보")), 12.f, 590.f, TextMain, 0.94f);
        SLabel(HudFormat(TEXT("GROUND RANGE :  %6.1f m     ALTITUDE : %5.1f m"), TEXT("수평 거리 %6.1f m    고도 %5.1f m"), Source.Size2D() / 100., Source.Z / 100.),
               12.f, 614.f, Subtle, 0.86f);
        SLabel(HudFormat(TEXT("FLIGHT SPEED :  %6.1f m/s   APPROACH : %s"), TEXT("속도 %6.1f m/s    %s"),
               FlightSpeedMps, bInbound ? *HudFormat(TEXT("ETA %.1fs"), TEXT("남은 시간 %.1f초"), InboundEta) : HudText(TEXT("LOOP"), TEXT("순환 비행"))),
               12.f, 634.f, Subtle, 0.86f);
        const FString FixCoord = (bFresh && bNetworkLocated && !bIsClutter)
            ? HudFormat(TEXT("7N RANSAC FIX:  X %+6.0fm  Y %+6.0fm  Z %4.0fm"), TEXT("추정 위치 X %+6.0fm  Y %+6.0fm  Z %4.0fm"),
                NetworkEstimate.X / 100., NetworkEstimate.Y / 100., NetworkEstimate.Z / 100.)
            : (bIsClutter ? FString(HudText(TEXT("7N RANSAC FIX:  BLOCKED BY CONTENT CLUTTER GATE"), TEXT("자연 소음으로 판단해 위치 추정 제외")))
                          : FString(HudText(TEXT("7N RANSAC FIX:  AWAITING >=4 NODE 5-DEG CONSENSUS"), TEXT("위치 추정에 필요한 센서 합의 대기 중"))));
        SLabel(FixCoord, 12.f, 656.f, bIsClutter ? ClassBarColors[3] : ActiveAccent, 0.86f);
        SLabel(HudText(TEXT("KEYS: [F1..F4]SIG [F5]WAV [1/2]ROUTE [3]VIEW [4]DRONE"), TEXT("F1~F4 음원 · F5 WAV · 1/2 경로 · 3 시점 · 4 기체")), 12.f, 682.f, Subtle, 0.74f);

        // 7-node vote strip at bottom
        SLabel(HudText(TEXT("7-NODE CONSENSUS VOTES:"), TEXT("7개 센서의 판단")), 12.f, 704.f, Subtle, 0.80f);
        for (int32 N = 0; N < 7; ++N)
        {
            const float BX = 12.f + N * 51.5f;
            const int32 St = (bFresh && bHasAiPrediction) ? NodeVoteState[N] : 0;
            const FLinearColor Fill = St == 1 ? FLinearColor(.05f, .32f, .20f, .96f)
                : (St == 2 ? FLinearColor(.42f, .17f, .05f, .96f) : FLinearColor(.07f, .09f, .12f, .94f));
            const FLinearColor Edge = St == 1 ? FLinearColor(.24f, .92f, .58f, 1.f)
                : (St == 2 ? FLinearColor(1.f, .52f, .16f, 1.f) : FLinearColor(.32f, .38f, .44f, .85f));
            SRect(BX, 722.f, 47.f, 26.f, Fill);
            SLine(BX, 722.f, BX + 47.f, 722.f, Edge, 1.2f);
            SLine(BX, 748.f, BX + 47.f, 748.f, Edge, 1.2f);
            SLabel(FString::Printf(TEXT("%s %s"), NodeNames[N], St == 1 ? TEXT("OK") : (St == 2 ? TEXT("CL") : TEXT("--"))),
                   BX + 4.f, 728.f, FLinearColor::White, 0.78f);
        }
    }
    else // [3: SIGNAL] 7-Node Multi-Trace Oscilloscope & XAI Analysis View
    {
        DrawSignalTab(SideX, 58.f * SY, SX, SY, bFresh);
    }
}

void ABenchmarkHUD::DrawRadarWidget(float BaseX, float BaseY, float SX, float SY, float WidgetH, bool bFresh, bool bCompact)
{
    const float SF = FMath::Min(SX, SY);
    const FLinearColor Border(.20f, .42f, .52f, .75f);
    const FLinearColor Text(.86f, .94f, .99f);
    const FLinearColor Subtle(.58f, .74f, .82f);
    const FLinearColor Grid(.075f, .20f, .26f, .62f);
    const FLinearColor Ground(.18f, .41f, .50f, .80f);
    const FLinearColor SourceColor(1, .83f, .52f);
    const FLinearColor FixColor(.95f, .98f, 1);

    auto Line = [&](FVector2D A, FVector2D B, FLinearColor Col, float W = 1.f)
    {
        DrawLine(BaseX + A.X * SX, BaseY + A.Y * SY, BaseX + B.X * SX, BaseY + B.Y * SY, Col, W * SF);
    };
    auto Label = [&](const FString& Str, FVector2D At, FLinearColor Col, float FScale = 0.88f)
    {
        DrawHudText(Str, Col, BaseX + At.X * SX, BaseY + At.Y * SY, SF * FScale);
    };
    auto Diamond = [&](FVector2D At, float R, FLinearColor Col)
    {
        Line(At + FVector2D(0, -R), At + FVector2D(R, 0), Col, 1.3f);
        Line(At + FVector2D(R, 0), At + FVector2D(0, R), Col, 1.3f);
        Line(At + FVector2D(0, R), At - FVector2D(R, 0), Col, 1.3f);
        Line(At - FVector2D(R, 0), At - FVector2D(0, R), Col, 1.3f);
    };

    Label(HudText(TEXT("7-NODE MULTI-HEMISPHERE RADAR"), TEXT("7개 센서 방향 레이더")), {12, 5}, Text, 0.92f);
    Label(bInbound ? HudText(TEXT("2 INBOUND"), TEXT("2 접근")) : HudText(TEXT("1 LOOP"), TEXT("1 순환")), {294, 5}, SourceColor, 0.84f);
    Label(HudText(TEXT("F1 QUAD  F2 FIXED  F3 HELI  F4 CLUTTER"), TEXT("F1 쿼드  F2 고정익  F3 헬기  F4 소음")), {12, 22}, GetAiClassColor(), 0.76f);
    Label(HudText(TEXT("SOLID:INLIER"), TEXT("실선: 채택")), {288, 22}, Subtle, 0.74f);

    const float CenterY = bCompact ? 168.f : 272.f;
    const float RadScale = bCompact ? 116.f : 158.f;
    const float FooterY = WidgetH - 44.f;

    const FVector Source = Drone->GetActorLocation();
    const double GroundRangeM = Source.Size2D() / 100.;
    auto CountCoverage = [&](const FVector& Point)
    {
        int32 Cnt = 0;
        if (bNetworkReady)
            for (const FVector& Node : NetworkOrigins)
                Cnt += Point.Z >= Node.Z && FVector::DistSquared(Point, Node) <= FMath::Square(CoverageRadiusCm);
        return Cnt;
    };
    const bool bShowFix = bFresh && bNetworkReady && bNetworkLocated && !bIsClutter
        && CountCoverage(NetworkEstimate) >= 2;
    const bool bFixInScope = bShowFix && NetworkEstimate.Size2D() <= RadarRadiusCm
        && NetworkEstimate.Z >= 0 && NetworkEstimate.Z <= RadarRadiusCm;

    auto Project = [&](const FVector& P)
    {
        const FVector Q = P / RadarRadiusCm;
        return FVector2D(190.f + RadScale * float(.82 * Q.X - .57 * Q.Y),
                         CenterY + RadScale * float(.36 * (.57 * Q.X + .82 * Q.Y) - .86 * Q.Z));
    };
    auto Ring = [&](FVector Origin, double El, double RadCm, FLinearColor Col, int32 Segs)
    {
        FVector2D Last = Project(Origin + ScopeDirection(0, El) * RadCm);
        for (int32 I = 1; I <= Segs; ++I)
        {
            const FVector2D Here = Project(Origin + ScopeDirection(360.0 * I / Segs, El) * RadCm);
            Line(Last, Here, Col);
            Last = Here;
        }
    };

    if (bNetworkReady)
    {
        struct FCoverageEdge { double X; int32 Delta; };
        double SliceRadiiSq[7];
        for (int32 I = 0; I < 7; ++I)
        {
            const double H = Source.Z - NetworkOrigins[I].Z;
            SliceRadiiSq[I] = H >= 0 ? FMath::Square(CoverageRadiusCm) - FMath::Square(H) : -1;
        }
        for (double SliceY = -RadarRadiusCm; SliceY < RadarRadiusCm; SliceY += 5200)
        {
            TArray<FCoverageEdge, TInlineAllocator<14>> Edges;
            for (int32 I = 0; I < 7; ++I)
            {
                const FVector& O = NetworkOrigins[I];
                const double SpanSq = SliceRadiiSq[I] - FMath::Square(SliceY - O.Y);
                if (SpanSq <= 0) continue;
                const double Span = FMath::Sqrt(SpanSq);
                Edges.Add({O.X - Span, 1});
                Edges.Add({O.X + Span, -1});
            }
            Edges.Sort([](const FCoverageEdge& A, const FCoverageEdge& B) { return A.X < B.X; });
            int32 Cnt = 0;
            double StartX = 0;
            for (const FCoverageEdge& E : Edges)
            {
                Cnt += E.Delta;
                if (Cnt == 2 && E.Delta == 1) StartX = E.X;
                if (Cnt == 1 && E.Delta == -1)
                    Line(Project({StartX, SliceY, Source.Z}), Project({E.X, SliceY, Source.Z}),
                         FLinearColor(.11f, .47f, .38f, .34f), 1.1f);
            }
        }
        for (int32 I = 0; I < 7; ++I)
        {
            const FVector& O = NetworkOrigins[I];
            FLinearColor Wire = NodeColors[I] * .25f;
            Wire.A = .25f;
            Ring(O, 0, CoverageRadiusCm, Wire, 22);
            Ring(O, 30, CoverageRadiusCm, Wire * .55f, 20);
            Ring(O, 60, CoverageRadiusCm, Wire * .55f, 16);
        }
    }

    for (const FRangeRing& R : RangeRings)
        Ring(FVector::ZeroVector, 0, R.RadiusCm, R.RadiusCm == RadarRadiusCm ? Ground : Grid, 48);
    for (int32 Az = 0; Az < 360; Az += 90)
    {
        const FVector2D At = Project(1.11 * RadarRadiusCm * ScopeDirection(Az, 0));
        Label(FString::Printf(TEXT("%d\u00b0"), Az), At - FVector2D(8, 6), Subtle, 0.80f);
    }
    for (int32 I = 0; I < UE_ARRAY_COUNT(PerimeterCm); ++I)
    {
        if (I == 5 || I == UE_ARRAY_COUNT(PerimeterCm) - 1) continue;
        Line(Project(PerimeterCm[I]), Project(PerimeterCm[I + 1]), Ground, 1.4f);
    }

    int32 InlierCount = 0;
    for (int32 I = 0; bNetworkReady && I < 7; ++I)
    {
        const FVector& O = NetworkOrigins[I];
        const FVector2D Marker = Project(O);
        const FLinearColor Col = NodeColors[I];
        if (bFresh && NetworkValid[I])
        {
            const FVector& Dir = NetworkDirections[I];
            const double Along = FVector::DotProduct(O, Dir);
            const double Exit = FMath::Max(0., -Along + FMath::Sqrt(FMath::Max(0.,
                FMath::Square(RadarRadiusCm) - O.SizeSquared() + Along * Along)));
            if (NetworkInlier[I] && !bIsClutter)
            {
                ++InlierCount;
                const double End = bFixInScope
                    ? FMath::Clamp(FVector::DotProduct(NetworkEstimate - O, Dir), 0., Exit) : Exit;
                Line(Marker, Project(O + Dir * End), Col, 1.35f);
            }
            else
            {
                const FVector2D ScreenRay = Project(O + Dir * FMath::Min(Exit, CoverageRadiusCm)) - Marker;
                const double Len = ScreenRay.Size();
                const FVector2D Step = ScreenRay.GetSafeNormal();
                FLinearColor Rej = bIsClutter ? FLinearColor(1.f, .42f, .24f, .55f) : (Col * .52f);
                Rej.A = .55f;
                for (double At = 0; At < Len; At += 7.5)
                    Line(Marker + At * Step, Marker + FMath::Min(Len, At + 3.2) * Step, Rej);
            }
        }
        Diamond(Marker, I == 0 ? 3.2f : 2.6f, Col);
        Label(NodeNames[I], Marker + FVector2D(4, -11), Col, 0.84f);
    }

    if (bFixInScope)
    {
        const FVector2D Fix = Project(NetworkEstimate);
        Line(Fix + FVector2D(-6, 0), Fix + FVector2D(6, 0), FixColor, 1.4f);
        Line(Fix + FVector2D(0, -6), Fix + FVector2D(0, 6), FixColor, 1.4f);
    }

    const double Now = GetWorld()->GetTimeSeconds();
    const FLinearColor BlipColor = (bFresh && bHasAiPrediction) ? GetAiClassColor() : SourceColor;
    for (int32 I = 1; I < ScopeTrail.Num(); ++I)
    {
        const float Op = float(FMath::Clamp(1. - (Now - ScopeTrail[I - 1].Time) / 3., 0., 1.));
        FLinearColor Tail = BlipColor;
        Tail.A = .82f * Op;
        Line(Project(ScopeTrail[I - 1].Position), Project(ScopeTrail[I].Position), Tail, 1.8f);
    }
    if (GroundRangeM <= RadarRadiusCm / 100. + .01)
    {
        const FVector2D Blip = Project(Source);
        const FVector2D Gnd = Project(FVector(Source.X, Source.Y, 0));
        Line(Blip, Gnd, FLinearColor(.47f, .36f, .22f));
        Diamond(Blip, 4.4f, BlipColor);
        const FString BlipTag = (bFresh && bHasAiPrediction) ? FormatAiBadge(TEXT("")) : FString(HudText(TEXT("[SYNC]"), TEXT("[연결 중]")));
        const float TagW = 114.f;
        const FVector2D Tag(FMath::Clamp(float(Blip.X + 8.f), 10.f, 370.f - TagW),
                            FMath::Clamp(float(Blip.Y - 20.f), 40.f, FooterY - 22.f));
        DrawRect(FLinearColor(.012f, .025f, .040f, .94f), BaseX + Tag.X * SX, BaseY + Tag.Y * SY, TagW * SX, 15.f * SY);
        Label(BlipTag, Tag + FVector2D(4, 1), BlipColor, 0.82f);
    }

    Line({12, FooterY}, {368, FooterY}, Border);
    Label(HudFormat(TEXT("SPD %.1f m/s"), TEXT("속도 %.1f m/s"), FlightSpeedMps), {12, FooterY + 6}, Text, 0.88f);
    Label(bInbound ? HudFormat(TEXT("ETA %.1f s"), TEXT("남은 시간 %.1f초"), InboundEta) : FString(HudText(TEXT("ETA --"), TEXT("남은 시간 --"))),
          {138, FooterY + 6}, Text, 0.88f);
    Label(HudFormat(TEXT("DIST %.0f m"), TEXT("거리 %.0f m"), GroundRangeM), {256, FooterY + 6}, Text, 0.88f);

    Label(HudFormat(TEXT("2+ OVLP @ %.0fm"), TEXT("중첩 높이 %.0fm"), Source.Z / 100.), {12, FooterY + 24},
          FLinearColor(.50f, .84f, .76f), 0.82f);
    FString StatusStr = HudText(TEXT("AWAITING AI"), TEXT("AI 응답 대기"));
    FLinearColor StatusCol = Subtle;
    if (bFresh && bHasAiPrediction)
    {
        if (bIsClutter) { StatusStr = FormatAiBadge(HudText(TEXT("REJECTED"), TEXT("제외"))); StatusCol = GetAiClassColor(); }
        else if (bFixInScope) { StatusStr = HudFormat(TEXT("%s 3D FIX (%dN)"), TEXT("%s 3D 위치 (%d개)"), *FormatAiBadge(TEXT("")), InlierCount); StatusCol = GetAiClassColor(); }
        else if (bNetworkLocated) { StatusStr = FormatAiBadge(HudText(TEXT("3D FIX"), TEXT("3D 위치 확인"))); StatusCol = GetAiClassColor(); }
        else { StatusStr = FormatAiBadge(HudText(TEXT("DOA TRACK"), TEXT("방향 추적"))); StatusCol = Subtle; }
    }
    Label(StatusStr, {138, FooterY + 24}, StatusCol, 0.84f);
}

void ABenchmarkHUD::DrawXaiWidgets(float BaseX, float BaseY, float SX, float SY, bool bFresh, bool bShowVotes)
{
    const float SF = FMath::Min(SX, SY);
    const FLinearColor PanelBg(.005f, .011f, .018f, .96f);
    const FLinearColor GridCol(.09f, .22f, .29f, .55f);
    const FLinearColor Border(.17f, .36f, .46f, .76f);
    const FLinearColor Text(.86f, .94f, .99f);
    const FLinearColor Subtle(.56f, .72f, .80f);
    const FLinearColor ActiveCol = GetAiClassColor();

    auto Line = [&](float X0, float Y0, float X1, float Y1, FLinearColor Col, float W = 1.f)
    {
        DrawLine(BaseX + X0 * SX, BaseY + Y0 * SY, BaseX + X1 * SX, BaseY + Y1 * SY, Col, W * SF);
    };
    auto Rect = [&](float X0, float Y0, float W0, float H0, FLinearColor Col)
    {
        DrawRect(Col, BaseX + X0 * SX, BaseY + Y0 * SY, W0 * SX, H0 * SY);
    };
    auto Label = [&](const FString& Str, float X0, float Y0, FLinearColor Col, float FScale = 0.84f)
    {
        DrawHudText(Str, Col, BaseX + X0 * SX, BaseY + Y0 * SY, SF * FScale);
    };

    // 1) REAL-TIME OSCILLOSCOPE (WAVEFORM · TIME DOMAIN)
    Label(HudText(TEXT("WAVEFORM · TIME DOMAIN"), TEXT("소리 파형")), 12.f, 2.f, Text, 0.88f);
    Label(HudFormat(TEXT("REF:%s (72ms)"), TEXT("기준 %s (72ms)"), *RepNodeId), 266.f, 3.f, Subtle, 0.78f);
    const float WX = 12.f, WY = 20.f, WW = 356.f, WH = 74.f;
    Rect(WX, WY, WW, WH, PanelBg);
    Line(WX, WY, WX + WW, WY, Border);
    Line(WX, WY + WH, WX + WW, WY + WH, Border);
    Line(WX, WY, WX, WY + WH, Border);
    Line(WX + WW, WY, WX + WW, WY + WH, Border);
    const float WMidY = WY + WH * 0.5f;
    Line(WX + 2.f, WMidY, WX + WW - 2.f, WMidY, GridCol, 1.f);
    for (int32 G = 1; G < 8; ++G)
        Line(WX + WW * G / 8.f, WY + 2.f, WX + WW * G / 8.f, WY + WH - 2.f, GridCol * 0.6f, 1.f);

    if (bFresh && bHasAiPrediction)
    {
        const double TNow = GetWorld()->GetTimeSeconds();
        for (int32 I = 0; I < 63; ++I)
        {
            const float X0 = WX + 4.f + (WW - 8.f) * (I / 63.f);
            const float X1 = WX + 4.f + (WW - 8.f) * ((I + 1) / 63.f);
            // Subtle live 60fps micro-jitter around actual 5Hz DSO trace so trace stays organically alive
            const float Live0 = FMath::Clamp(WaveformDisplay[I] + 0.03f * FMath::Sin(float(TNow * 19.0 + I * 0.7)), -1.f, 1.f);
            const float Live1 = FMath::Clamp(WaveformDisplay[I + 1] + 0.03f * FMath::Sin(float(TNow * 19.0 + (I + 1) * 0.7)), -1.f, 1.f);
            const float Y0 = WMidY - Live0 * (WH * 0.43f);
            const float Y1 = WMidY - Live1 * (WH * 0.43f);
            Line(X0, Y0, X1, Y1, ActiveCol, 1.75f);
        }
    }

    // 2) 24-BAND LOG-MEL SPECTRUM (30Hz, 250Hz, 1kHz, 5kHz)
    const float SY0 = 102.f;
    Label(HudText(TEXT("LOG-MEL SPECTRUM (24 BANDS)"), TEXT("주파수별 소리 세기 (24밴드)")), 12.f, SY0, Text, 0.88f);
    const float BX = 12.f, BY = SY0 + 18.f, BW = 356.f, BH = 64.f;
    Rect(BX, BY, BW, BH, PanelBg);
    Line(BX, BY, BX + BW, BY, Border);
    Line(BX, BY + BH, BX + BW, BY + BH, Border);
    Line(BX, BY, BX, BY + BH, Border);
    Line(BX + BW, BY, BX + BW, BY + BH, Border);

    const float ColStep = (BW - 12.f) / 24.f;
    for (int32 B = 0; B < 24; ++B)
    {
        const float Val = (bFresh && bHasAiPrediction) ? FMath::Clamp(SpectrumDisplay[B], 0.03f, 1.f) : 0.03f;
        const float BarH = Val * (BH - 10.f);
        const float BarX = BX + 6.f + B * ColStep;
        FLinearColor BarCol = ActiveCol * (0.45f + 0.55f * Val);
        BarCol.A = 0.94f;
        Rect(BarX, BY + BH - 3.f - BarH, ColStep - 2.4f, BarH, BarCol);
        if (bFresh && bHasAiPrediction && SpectrumPeaks[B] > 0.06f)
        {
            const float PeakY = BY + BH - 3.f - FMath::Clamp(SpectrumPeaks[B], 0.f, 1.f) * (BH - 10.f);
            Line(BarX, PeakY, BarX + ColStep - 2.4f, PeakY, FLinearColor::White, 1.1f);
        }
    }
    // Calibrated log-frequency ticks: 30Hz (band 1.6), 250Hz (band 9.8), 1kHz (band 15.2), 5kHz (band 21.4)
    struct FFreqTick { float Band; const TCHAR* Name; };
    const FFreqTick Ticks[] = {{1.6f, TEXT("30Hz")}, {9.8f, TEXT("250Hz")}, {15.2f, TEXT("1kHz")}, {21.4f, TEXT("5kHz")}};
    for (const FFreqTick& Tk : Ticks)
    {
        const float TX = BX + 6.f + (Tk.Band + 0.4f) * ColStep;
        Line(TX, BY + BH, TX, BY + BH + 4.f, Subtle, 1.1f);
        Label(Tk.Name, TX - 13.f, BY + BH + 4.f, Subtle, 0.76f);
    }

    // 3) MULTI-ACCDOA ||v||_2 & 7-NODE CONSENSUS
    const float AY0 = SY0 + 102.f;
    Label(HudText(TEXT("MULTI-ACCDOA ||v||_2 & 7-NODE CONSENSUS"), TEXT("AI 분류 점수 · 7개 센서 판단")), 12.f, AY0, Text, 0.88f);
    const TCHAR* KoreanNames[] = {TEXT("쿼드콥터"), TEXT("고정익 무인기"), TEXT("대형 헬기"), TEXT("자연 소음")};
    const float GaugeX = 96.f, GaugeW = 224.f;
    for (int32 C = 0; C < 4; ++C)
    {
        const float RY = AY0 + 20.f + C * 20.f;
        const float NormVal = (bFresh && bHasAiPrediction) ? FMath::Clamp(ClassNormDisplay[C], 0.f, 1.f) : 0.f;
        const TCHAR* ClassLabel = HudText(ClassShortNames[C], KoreanNames[C]);
        const bool bTop = GetShortClassLabel() == ClassLabel;
        Label(ClassLabel, 12.f, RY, bTop ? ClassBarColors[C] : Subtle, 0.80f);
        Rect(GaugeX, RY + 2.f, GaugeW, 12.f, FLinearColor(.04f, .07f, .10f, .95f));
        if (NormVal > 0.005f)
            Rect(GaugeX, RY + 2.f, GaugeW * NormVal, 12.f, ClassBarColors[C] * (bTop ? 1.f : 0.72f));
        Line(GaugeX, RY + 2.f, GaugeX + GaugeW, RY + 2.f, Border * 0.7f);
        Line(GaugeX, RY + 14.f, GaugeX + GaugeW, RY + 14.f, Border * 0.7f);
        if (C == 3)
        {
            // Clutter gate threshold marker (0.35)
            const float GateX = GaugeX + GaugeW * 0.35f;
            Line(GateX, RY, GateX, RY + 16.f, FLinearColor(1.f, .38f, .32f, .95f), 1.5f);
        }
        Label(FString::Printf(TEXT("%3d%%"), FMath::RoundToInt(NormVal * 100.f)), 326.f, RY,
              bTop ? ClassBarColors[C] : Subtle, 0.80f);
    }

    if (bShowVotes)
    {
        const float VY = AY0 + 106.f;
        for (int32 N = 0; N < 7; ++N)
        {
            const float VX = 12.f + N * 51.5f;
            const float VW = 47.f;
            const float VH = 32.f;
            const int32 St = (bFresh && bHasAiPrediction) ? NodeVoteState[N] : 0;
            // Green = Adopted Inlier, Orange = Clutter, Grey = Outlier
            const FLinearColor Fill = St == 1 ? FLinearColor(.05f, .33f, .20f, .96f)
                : (St == 2 ? FLinearColor(.45f, .18f, .04f, .96f) : FLinearColor(.08f, .10f, .13f, .94f));
            const FLinearColor Edge = St == 1 ? FLinearColor(.24f, .94f, .58f, 1.f)
                : (St == 2 ? FLinearColor(1.0f, .54f, .16f, 1.f) : FLinearColor(.34f, .40f, .46f, .85f));
            const TCHAR* StTag = St == 1 ? HudText(TEXT("INLR"), TEXT("채택")) : (St == 2 ? HudText(TEXT("CLUT"), TEXT("소음")) : HudText(TEXT("OUT"), TEXT("제외")));
            Rect(VX, VY, VW, VH, Fill);
            Line(VX, VY, VX + VW, VY, Edge, 1.3f);
            Line(VX, VY + VH, VX + VW, VY + VH, Edge, 1.3f);
            Line(VX, VY, VX, VY + VH, Edge, 1.f);
            Line(VX + VW, VY, VX + VW, VY + VH, Edge, 1.f);
            Label(NodeNames[N], VX + 5.f, VY + 2.f, FLinearColor::White, 0.78f);
            Label(StTag, VX + 5.f, VY + 16.f, Edge, 0.72f);
        }
    }
}

void ABenchmarkHUD::DrawSignalTab(float BaseX, float BaseY, float SX, float SY, bool bFresh)
{
    const float SF = FMath::Min(SX, SY);
    const FLinearColor PanelBg(.005f, .011f, .018f, .96f);
    const FLinearColor Border(.17f, .36f, .46f, .76f);
    const FLinearColor Text(.86f, .94f, .99f);
    const FLinearColor Subtle(.56f, .72f, .80f);

    auto Line = [&](float X0, float Y0, float X1, float Y1, FLinearColor Col, float W = 1.f)
    {
        DrawLine(BaseX + X0 * SX, BaseY + Y0 * SY, BaseX + X1 * SX, BaseY + Y1 * SY, Col, W * SF);
    };
    auto Rect = [&](float X0, float Y0, float W0, float H0, FLinearColor Col)
    {
        DrawRect(Col, BaseX + X0 * SX, BaseY + Y0 * SY, W0 * SX, H0 * SY);
    };
    auto Label = [&](const FString& Str, float X0, float Y0, FLinearColor Col, float FScale = 0.82f)
    {
        DrawHudText(Str, Col, BaseX + X0 * SX, BaseY + Y0 * SY, SF * FScale);
    };

    Label(HudText(TEXT("7-NODE OSCILLOSCOPE & PER-SENSOR XAI VOTES"), TEXT("7개 센서 파형과 분류 결과")), 12.f, 4.f, Text, 0.88f);
    const double TNow = GetWorld()->GetTimeSeconds();

    for (int32 N = 0; N < 7; ++N)
    {
        const float RY = 24.f + N * 55.f;
        const int32 St = (bFresh && bHasAiPrediction) ? NodeVoteState[N] : 0;
        const FLinearColor BadgeFill = St == 1 ? FLinearColor(.05f, .33f, .20f, .96f)
            : (St == 2 ? FLinearColor(.45f, .18f, .04f, .96f) : FLinearColor(.08f, .10f, .13f, .94f));
        const FLinearColor Edge = St == 1 ? FLinearColor(.24f, .94f, .58f, 1.f)
            : (St == 2 ? FLinearColor(1.0f, .54f, .16f, 1.f) : FLinearColor(.36f, .42f, .48f, .85f));

        Rect(12.f, RY, 356.f, 49.f, PanelBg);
        Line(12.f, RY, 368.f, RY, Border * 0.8f);
        Line(12.f, RY + 49.f, 368.f, RY + 49.f, Border * 0.8f);

        // Node badge pill on left
        Rect(14.f, RY + 4.f, 42.f, 41.f, BadgeFill);
        Line(14.f, RY + 4.f, 56.f, RY + 4.f, Edge, 1.2f);
        Line(14.f, RY + 45.f, 56.f, RY + 45.f, Edge, 1.2f);
        Label(NodeNames[N], 20.f, RY + 7.f, FLinearColor::White, 0.86f);
        Label(St == 1 ? HudText(TEXT("INLR"), TEXT("채택")) : (St == 2 ? HudText(TEXT("CLUT"), TEXT("소음")) : HudText(TEXT("OUT"), TEXT("제외"))), 18.f, RY + 25.f, Edge, 0.72f);

        // Per-node 32-point waveform trace in middle
        const float WX0 = 62.f, WW = 198.f, WMid = RY + 24.5f;
        Line(WX0, WMid, WX0 + WW, WMid, Border * 0.45f);
        if (bFresh && bHasAiPrediction)
        {
            const FLinearColor TraceCol = St == 2 ? ClassBarColors[3] : (St == 1 ? NodeColors[N] : Subtle * 0.75f);
            for (int32 K = 0; K < 31; ++K)
            {
                const float X0 = WX0 + WW * (K / 31.f);
                const float X1 = WX0 + WW * ((K + 1) / 31.f);
                const float V0 = FMath::Clamp(NodeWaveDisplay[N][K] + 0.02f * FMath::Sin(float(TNow * 17.0 + K + N)), -1.f, 1.f);
                const float V1 = FMath::Clamp(NodeWaveDisplay[N][K + 1] + 0.02f * FMath::Sin(float(TNow * 17.0 + K + 1 + N)), -1.f, 1.f);
                Line(X0, WMid - V0 * 18.f, X1, WMid - V1 * 18.f, TraceCol, St == 1 ? 1.5f : 1.1f);
            }
        }

        // Right column: per-node predicted class & confidence
        const FString NodeCls = (bFresh && bHasAiPrediction) ? ShortNodeClass(NodeVoteClass[N], bKoreanHud) : FString(TEXT("--"));
        const int32 NodePct = (bFresh && bHasAiPrediction) ? FMath::RoundToInt(NodeVoteConf[N] * 100.f) : 0;
        Label(FString::Printf(TEXT("%s %3d%%"), *NodeCls, NodePct), 268.f, RY + 8.f, Edge, 0.84f);
        Rect(268.f, RY + 29.f, 92.f, 9.f, FLinearColor(.04f, .07f, .10f, .95f));
        Rect(268.f, RY + 29.f, 92.f * FMath::Clamp(NodeVoteConf[N], 0.f, 1.f), 9.f, Edge);
    }

    // Bottom compact spectrum + Multi-ACCDOA summary
    Line(8.f, 414.f, 372.f, 414.f, Border, 1.1f);
    DrawXaiWidgets(BaseX, BaseY + 418.f * SY, SX, SY * 0.82f, bFresh, false);
}
