#include "AcousticBenchmark.h"

#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/World.h"

namespace
{
constexpr double RadarRadiusCm = 140000.;
constexpr double CoverageRadiusCm = 55000.;
struct FRangeRing
{
    double RadiusCm;
    const TCHAR* Label;
};
const FRangeRing RangeRings[] = {
    {RadarRadiusCm, TEXT("1,400 m")},
    {100000, TEXT("1,000 m")},
    {60000, TEXT("600 m")},
    {30000, TEXT("300 m")},
    {10000, TEXT("100 m")}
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

FVector ScopeDirection(double Azimuth, double Elevation)
{
    return FRotator(Elevation, -Azimuth, 0).Vector();
}
}

FBox2D ABenchmarkHUD::HemisphereBounds(float Scale) const
{
    const float Size = bScopeExpanded ? 1.30f : 1.f;
    const float S = FMath::Min3(Scale * Size, Canvas->ClipX / 535.f, Canvas->ClipY / 405.f);
    const FVector2D Corner(Canvas->ClipX - 16*S, Canvas->ClipY - 16*S);
    return FBox2D(Corner - S * FVector2D(380, 301), Corner);
}

void ABenchmarkHUD::DrawAerialNodes(float S, bool bFresh)
{
    for (int32 I = 0; bNetworkReady && I < 7; ++I)
    {
        // Masts are a few pixels tall from here, so mark each one and where its PTZ head really points.
        const FVector Aim = NetworkHeads[I]->GetActorQuat().RotateVector(FVector(0, -1, 0));
        FVector2D At, Tip;
        if (!PlayerOwner->ProjectWorldLocationToScreen(NetworkOrigins[I], At)
            || !PlayerOwner->ProjectWorldLocationToScreen(NetworkOrigins[I] + 9000 * Aim, Tip)) continue;
        const bool bTracking = bFresh && NetworkInlier[I];
        FLinearColor Color = NodeColors[I];
        Color.A = bTracking ? 1.f : .8f;
        DrawLine(At.X, At.Y, Tip.X, Tip.Y, Color, (bTracking ? 2.2f : 1.1f) * S);
        DrawRect(Color, At.X - 2.5f*S, At.Y - 2.5f*S, 5*S, 5*S);
        DrawText(NodeNames[I], Color, At.X + 6*S, At.Y - 17*S, GEngine->GetSmallFont(), S * 1.25f);
    }
    // Every position the fusion returned on this pass, including those beyond the radar's 550 m overlap.
    for (int32 I = 0; I < PassFixes.Num(); ++I)
    {
        FVector2D At;
        if (!PlayerOwner->ProjectWorldLocationToScreen(PassFixes[I], At)) continue;
        const bool bCurrent = bFresh && bNetworkLocated && I == PassFixes.Num() - 1;
        const FLinearColor White(1, 1, 1, bCurrent ? 1.f : .6f);
        const float R = (bCurrent ? 9 : 4) * S;
        DrawLine(At.X - R, At.Y, At.X + R, At.Y, White, (bCurrent ? 2.4f : 1.4f) * S);
        DrawLine(At.X, At.Y - R, At.X, At.Y + R, White, (bCurrent ? 2.4f : 1.4f) * S);
        if (bCurrent)
        {
            const FString FixBadge = FormatAiBadge(TEXT("3D FIX"));
            DrawRect(FLinearColor(.012f, .026f, .040f, .88f), At.X - 98*S, At.Y - 30*S, 196*S, 19*S);
            DrawText(FixBadge, GetAiClassColor(), At.X - 92*S, At.Y - 28*S, GEngine->GetSmallFont(), S * 1.18f);
        }
    }
}

void ABenchmarkHUD::DrawHemisphere(float Scale, bool bFresh)
{
    if (!Drone) return;
    const FBox2D Bounds = HemisphereBounds(Scale);
    const float S = Bounds.GetSize().X / 380;
    const float X = Bounds.Min.X;
    const float Y = Bounds.Min.Y;
    const FLinearColor Border(.25f, .48f, .59f, .80f);
    const FLinearColor Text(.84f, .93f, .98f);
    const FLinearColor Subtle(.61f, .76f, .83f);
    const FLinearColor Grid(.075f, .20f, .26f, .60f);
    const FLinearColor Ground(.18f, .41f, .50f, .78f);
    const FLinearColor SourceColor(1, .83f, .52f);
    const FLinearColor FixColor(.93f, .96f, 1);
    UFont* Font = GEngine->GetSmallFont();

    auto Line = [&](FVector2D A, FVector2D B, FLinearColor Color, float Weight = 1.f)
    {
        DrawLine(X + A.X * S, Y + A.Y * S, X + B.X * S, Y + B.Y * S, Color, Weight * S);
    };
    auto Label = [&](const FString& Value, FVector2D At, FLinearColor Color = FLinearColor::White,
                     float FontScale = 1.f)
    {
        DrawText(Value, Color, X + At.X * S, Y + At.Y * S, Font, S * FontScale);
    };
    auto Diamond = [&](FVector2D At, float Radius, FLinearColor Color)
    {
        Line(At + FVector2D(0, -Radius), At + FVector2D(Radius, 0), Color, 1.4f);
        Line(At + FVector2D(Radius, 0), At + FVector2D(0, Radius), Color, 1.4f);
        Line(At + FVector2D(0, Radius), At - FVector2D(Radius, 0), Color, 1.4f);
        Line(At - FVector2D(Radius, 0), At - FVector2D(0, Radius), Color, 1.4f);
    };

    DrawRect(FLinearColor(.018f, .036f, .053f, .88f), X, Y, 380 * S, 301 * S);
    Line({0, 0}, {380, 0}, Border, 1.2f);
    Line({0, 0}, {0, 301}, Border);
    Line({380, 0}, {380, 301}, Border);
    Line({0, 301}, {380, 301}, Border);
    Label(TEXT("7-NODE AI SELD RADAR"), {13, 10}, Text, 1.14f);
    Label(bInbound ? TEXT("2  HIGH-SPEED INBOUND") : TEXT("1  WAYPOINT LOOP"),
          {208, 11}, SourceColor);
    Line({13, 31}, {367, 31}, Border);
    Label(TEXT("F1 QUAD  F2 FIXED  F3 HELI  F4 CLUTTER"), {13, 39}, GetAiClassColor(), .84f);
    Label(TEXT("SOLID INLIER   DASH REJECT"), {233, 39}, Subtle, .82f);

    const FVector Source = Drone->GetActorLocation();
    const double GroundRangeM = Source.Size2D() / 100;
    auto CountCoverage = [&](const FVector& Point)
    {
        int32 Count = 0;
        if (bNetworkReady)
        {
            for (const FVector& Node : NetworkOrigins)
            {
                Count += Point.Z >= Node.Z && FVector::DistSquared(Point, Node) <= FMath::Square(CoverageRadiusCm);
            }
        }
        return Count;
    };
    const bool bSourceInOverlap = CountCoverage(Source) >= 2;
    const bool bShowFix = bFresh && bNetworkReady && bNetworkLocated
        && CountCoverage(NetworkEstimate) >= 2;
    const bool bFixInScope = bShowFix && NetworkEstimate.Size2D() <= RadarRadiusCm && NetworkEstimate.Z >= 0
        && NetworkEstimate.Z <= RadarRadiusCm;
    auto Project = [&](const FVector& P)
    {
        const FVector Q = P / RadarRadiusCm;
        return FVector2D(190 + 142 * (.82 * Q.X - .57 * Q.Y),
                         178 + 142 * (.36 * (.57 * Q.X + .82 * Q.Y) - .86 * Q.Z));
    };
    auto Ring = [&](FVector Origin, double Elevation, double RadiusCm, FLinearColor Color, int32 Segments)
    {
        FVector2D Last = Project(Origin + ScopeDirection(0, Elevation) * RadiusCm);
        for (int32 I = 1; I <= Segments; ++I)
        {
            const FVector2D Here = Project(Origin + ScopeDirection(360.0 * I / Segments, Elevation) * RadiusCm);
            Line(Last, Here, Color);
            Last = Here;
        }
    };

    if (bNetworkReady)
    {
        struct FCoverageEdge
        {
            double X;
            int32 Delta;
        };
        double SliceRadiiSquared[7];
        for (int32 I = 0; I < 7; ++I)
        {
            const double Height = Source.Z - NetworkOrigins[I].Z;
            SliceRadiiSquared[I] = Height >= 0
                ? FMath::Square(CoverageRadiusCm) - FMath::Square(Height) : -1;
        }
        for (double SliceY = -RadarRadiusCm; SliceY < RadarRadiusCm; SliceY += 4600)
        {
            TArray<FCoverageEdge, TInlineAllocator<14>> Edges;
            for (int32 I = 0; I < 7; ++I)
            {
                const FVector& Origin = NetworkOrigins[I];
                const double SpanSquared = SliceRadiiSquared[I] - FMath::Square(SliceY - Origin.Y);
                if (SpanSquared <= 0) continue;
                const double Span = FMath::Sqrt(SpanSquared);
                Edges.Add({Origin.X - Span, 1});
                Edges.Add({Origin.X + Span, -1});
            }
            Edges.Sort([](const FCoverageEdge& A, const FCoverageEdge& B) { return A.X < B.X; });
            int32 Count = 0;
            double StartX = 0;
            for (const FCoverageEdge& Edge : Edges)
            {
                Count += Edge.Delta;
                if (Count == 2 && Edge.Delta == 1) StartX = Edge.X;
                if (Count == 1 && Edge.Delta == -1)
                {
                    Line(Project({StartX, SliceY, Source.Z}), Project({Edge.X, SliceY, Source.Z}),
                         FLinearColor(.11f, .47f, .38f, .35f), 1.15f);
                }
            }
        }

        for (int32 I = 0; I < 7; ++I)
        {
            const FVector& Origin = NetworkOrigins[I];
            FLinearColor Wire = NodeColors[I] * .26f;
            Wire.A = .26f;
            Ring(Origin, 0, CoverageRadiusCm, Wire, 24);
            Ring(Origin, 30, CoverageRadiusCm, Wire * .55f, 24);
            Ring(Origin, 60, CoverageRadiusCm, Wire * .55f, 20);
            for (int32 Az = 0; Az < 360; Az += 90)
            {
                FVector2D Last = Project(Origin + CoverageRadiusCm * ScopeDirection(Az, 0));
                for (int32 El = 15; El <= 90; El += 15)
                {
                    const FVector2D Here = Project(Origin + CoverageRadiusCm * ScopeDirection(Az, El));
                    Line(Last, Here, Wire);
                    Last = Here;
                }
            }
        }
    }
    for (const FRangeRing& Range : RangeRings)
        Ring(FVector::ZeroVector, 0, Range.RadiusCm, Range.RadiusCm == RadarRadiusCm ? Ground : Grid, 56);
    for (int32 Az = 0; Az < 360; Az += 90)
    {
        const FVector2D At = Project(1.12 * RadarRadiusCm * ScopeDirection(Az, 0));
        Label(FString::Printf(TEXT("%d\u00b0"), Az), At - FVector2D(8, 7), Subtle, .94f);
    }
    for (int32 I = 0; I < UE_ARRAY_COUNT(PerimeterCm); ++I)
    {
        if (I == 5 || I == UE_ARRAY_COUNT(PerimeterCm) - 1) continue;
        Line(Project(PerimeterCm[I]), Project(PerimeterCm[I + 1]), Ground, 1.55f);
    }

    int32 RangeIndex = 0;
    for (const FRangeRing& Range : RangeRings)
    {
        const FVector2D At = Project(Range.RadiusCm * ScopeDirection(230, 0));
        const FVector2D Anchor(23 + 57 * RangeIndex++, 230);
        Line(At, Anchor + FVector2D(10, -2), Grid);
        Label(Range.Label, Anchor, Subtle, .88f);
    }

    int32 InlierCount = 0;
    for (int32 I = 0; bNetworkReady && I < 7; ++I)
    {
        const FVector& Origin = NetworkOrigins[I];
        const FVector2D Marker = Project(Origin);
        const FLinearColor Color = NodeColors[I];
        if (bFresh && NetworkValid[I])
        {
            const FVector& Direction = NetworkDirections[I];
            const double Along = FVector::DotProduct(Origin, Direction);
            const double Exit = FMath::Max(0., -Along + FMath::Sqrt(FMath::Max(0.,
                FMath::Square(RadarRadiusCm) - Origin.SizeSquared() + Along * Along)));
            if (NetworkInlier[I])
            {
                ++InlierCount;
                const double End = bFixInScope
                    ? FMath::Clamp(FVector::DotProduct(NetworkEstimate - Origin, Direction), 0., Exit) : Exit;
                Line(Marker, Project(Origin + Direction * End), Color, 1.35f);
            }
            else
            {
                const FVector2D ScreenRay = Project(Origin + Direction * FMath::Min(Exit, CoverageRadiusCm)) - Marker;
                const double ScreenLength = ScreenRay.Size();
                const FVector2D Step = ScreenRay.GetSafeNormal();
                FLinearColor Rejected = Color * .52f;
                Rejected.A = .57f;
                for (double At = 0; At < ScreenLength; At += 8.)
                {
                    Line(Marker + At * Step, Marker + FMath::Min(ScreenLength, At + 3.5) * Step, Rejected);
                }
            }
        }
        Diamond(Marker, I == 0 ? 3.4f : 2.8f, Color);
        Label(NodeNames[I], Marker + FVector2D(5, -13), Color, 1.f);
    }

    if (bFixInScope)
    {
        const FVector2D Fix = Project(NetworkEstimate);
        Line(Fix + FVector2D(-6, 0), Fix + FVector2D(6, 0), FixColor, 1.3f);
        Line(Fix + FVector2D(0, -6), Fix + FVector2D(0, 6), FixColor, 1.3f);
    }

    const double Now = GetWorld()->GetTimeSeconds();
    for (int32 I = 1; I < ScopeTrail.Num(); ++I)
    {
        const double Age = Now - ScopeTrail[I - 1].Time;
        const float Opacity = float(FMath::Clamp(1. - Age / 3., 0., 1.));
        FLinearColor Tail = SourceColor;
        Tail.A = .82f * Opacity;
        Line(Project(ScopeTrail[I - 1].Position), Project(ScopeTrail[I].Position), Tail, 1.9f);
    }
    if (GroundRangeM <= RadarRadiusCm / 100 + .01)
    {
        const FLinearColor BlipColor = (bFresh && bHasAiPrediction) ? GetAiClassColor() : SourceColor;
        const FVector2D Blip = Project(Source);
        const FVector2D GroundPoint = Project(FVector(Source.X, Source.Y, 0));
        Line(Blip, GroundPoint, FLinearColor(.47f, .36f, .22f));
        Diamond(GroundPoint, 2.5f, FLinearColor(.56f, .44f, .27f));
        Diamond(Blip, 4.8f, BlipColor);
        const FString BlipTag = (bFresh && bHasAiPrediction) ? FormatAiBadge(TEXT("")) : FString(TEXT("[AWAITING AI]"));
        const float TagW = 116.f;
        FVector2D Tag(FMath::Clamp(float(Blip.X + 8.f), 10.f, 370.f - TagW),
                      FMath::Clamp(float(Blip.Y - 22.f), 54.f, 228.f));
        DrawRect(FLinearColor(.014f, .028f, .044f, .94f), X + Tag.X * S, Y + Tag.Y * S, TagW * S, 15 * S);
        Label(BlipTag, Tag + FVector2D(4, 1), BlipColor, .88f);
    }

    Line({13, 246}, {367, 246}, Border);
    Label(FString::Printf(TEXT("SPEED  %.1f m/s"), FlightSpeedMps), {13, 254}, Text, 1.05f);
    Label(bInbound ? FString::Printf(TEXT("ETA  %.1f s"), InboundEta) : FString(TEXT("ETA  --")),
          {144, 254}, Text, 1.05f);
    Label(FString::Printf(TEXT("DIST  %.0f m"), GroundRangeM), {254, 254}, Text, 1.05f);
    Label(FString::Printf(TEXT("2+ OVLP @ %.0f m"), Source.Z / 100.), {13, 278},
          FLinearColor(.50f, .83f, .75f), .88f);
    FString FixStatus = TEXT("WAITING FOR AI BRIDGE");
    FLinearColor StatusColor = Subtle;
    if (bNetworkReady && bFresh && bHasAiPrediction)
    {
        if (bIsClutter)
        {
            FixStatus = FormatAiBadge(TEXT("REJECTED"));
            StatusColor = GetAiClassColor();
        }
        else if (bFixInScope)
        {
            FixStatus = FString::Printf(TEXT("%s 3D FIX (%dN)"), *FormatAiBadge(TEXT("")), InlierCount);
            StatusColor = GetAiClassColor();
        }
        else if (bNetworkLocated)
        {
            FixStatus = FormatAiBadge(TEXT("3D FIX"));
            StatusColor = GetAiClassColor();
        }
        else
        {
            FixStatus = FormatAiBadge(bSourceInOverlap ? TEXT("NO 3D FIX") : TEXT("DOA TRACK"));
            StatusColor = Subtle;
        }
    }
    Label(FixStatus, {118, 278}, StatusColor, .90f);
    Label(bScopeExpanded ? TEXT("[R] MIN") : TEXT("[R] MAX"), {318, 278}, Subtle, .88f);
}
