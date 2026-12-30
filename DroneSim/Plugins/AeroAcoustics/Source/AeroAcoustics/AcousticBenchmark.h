#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Character.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "AcousticBenchmark.generated.h"

class ACameraActor;
class UCameraComponent;
class UAudioComponent;
class USoundWaveProcedural;
class UReverbEffect;
class FSocket;
class FInternetAddr;
class FJsonObject;

UCLASS()
class ABenchmarkWalker : public ACharacter
{
    GENERATED_BODY()
public:
    ABenchmarkWalker();
    void SetupPlayerInputComponent(UInputComponent* Input) override;
    void Tick(float Delta) override;
private:
    void MouseYaw(float Value);
    void MousePitch(float Value);
};

UCLASS()
class ABenchmarkHUD : public AHUD
{
    GENERATED_BODY()
public:
    void BeginPlay() override;
    void EndPlay(const EEndPlayReason::Type Reason) override;
    void Tick(float Delta) override;
    void DrawHUD() override;
private:
    void StartFlight();
    void StartAudio();
    void ApplyTargetMesh();
    void RefreshAudio(const FString& Clip);
    void InvalidateAudioSource();
    void SelectSourceSignature(int32 ClassIndex);
    void RebuildProceduralAudio(int32 ClassIndex);
    const TCHAR* HudText(const TCHAR* English, const TCHAR* Korean) const
    {
        return bKoreanHud ? Korean : English;
    }
    template <typename... Args>
    FString HudFormat(UE::Core::TCheckedFormatString<TCHAR, Args...> English,
                      UE::Core::TCheckedFormatString<TCHAR, Args...> Korean, Args... Values) const
    {
        return FString::Printf(bKoreanHud ? Korean : English, Values...);
    }
    void DrawHudText(const FString& Text, FLinearColor Color, float X, float Y, float Scale);
    const TCHAR* SourceHint() const;
    FString GetShortClassLabel() const;
    FString FormatAiBadge(const TCHAR* Suffix) const;
    FLinearColor GetAiClassColor() const;
    bool LoadNetworkPlan();
    void ApplyNetworkFrame(const FJsonObject& Frame, const FVector& SourceAtSample);
    int32 NetworkCoverage(const FVector& Point) const;
    void UpdateFlight(double Now, float Delta);
    void SendScene(int32 Seq);
    void ReadFrames();
    bool ApplyFrame(const FJsonObject& Frame);
    void DrawCompass(float Scale, bool bFresh);
    void DrawSource(float Scale);
    float ViewportWidth() const;
    FBox2D SidebarBounds() const;
    void DrawSidebar(float Scale, bool bFresh);
    void DrawRadarWidget(float X, float Y, float SX, float SY, float WidgetH, bool bFresh, bool bCompact);
    void DrawXaiWidgets(float X, float Y, float SX, float SY, bool bFresh, bool bShowVotes);
    void DrawSignalTab(float X, float Y, float SX, float SY, bool bFresh);
    void DrawSightlines() const;
    void SetAerial(bool bOn);
    void DrawAerialNodes(float Scale, bool bFresh);
    void CaptureCheck();

    UPROPERTY() TObjectPtr<AActor> Drone;
    UPROPERTY() TObjectPtr<AActor> Radar;
    UPROPERTY() TObjectPtr<ACameraActor> Aerial;
    UPROPERTY() TArray<TObjectPtr<AActor>> Heads;
    UPROPERTY() TArray<TObjectPtr<AActor>> NetworkHeads;
    UPROPERTY() TArray<TObjectPtr<AActor>> NetworkMasts;
    UPROPERTY() TObjectPtr<UAudioComponent> Audio;
    UPROPERTY() TObjectPtr<USoundWaveProcedural> Rotor;
    UPROPERTY() TObjectPtr<UReverbEffect> Reverb;
    TArray<int16> RotorLoop;
    struct FScopeTrailPoint
    {
        FVector Position;
        double Time;
    };
    TArray<FScopeTrailPoint> ScopeTrail;
    TArray<FVector> PassFixes;
    FRandomStream Noise{42};
    FSocket* Socket = nullptr;
    TSharedPtr<FInternetAddr> Bridge;
    FString Session;
    FString Mode;
    FString CaptureDir;
    FVector Origins[3]{};
    FVector Directions[3]{};
    double Azimuth[3]{};
    double Elevation[3]{};
    bool Valid[3]{};
    FVector Estimate{};
    FVector NetworkOrigins[7]{};
    FVector NetworkDirections[7]{};
    bool NetworkValid[7]{};
    bool NetworkInlier[7]{};
    bool NetworkNodeClutter[7]{};
    FVector NetworkEstimate{};
    bool bNetworkReady = false;
    bool bNetworkLocated = false;
    int32 SourceClassIndex = 0;
    int32 TargetPreset = 0;
    int32 AudioRevision = 0;
    FString AudioOverride;
    FString InputSource;
    FString PlayingClip;
    FString PredictedClass = TEXT("Quadcopter_Small");
    double ClassConfidence = 0.0;
    bool bIsClutter = false;
    bool bHasAiPrediction = false;
    UPROPERTY(Transient) TObjectPtr<UFont> KoreanHudFont;
    bool bKoreanHud = false;
    int32 SidebarTab = 0; // 0: [1: SPLIT], 1: [2: RADAR], 2: [3: SIGNAL]
    FBox2D TabHitBoxes[3]{};
    FString RepNodeId = TEXT("C");
    float WaveformTarget[64]{};
    float WaveformDisplay[64]{};
    float SpectrumTarget[24]{};
    float SpectrumDisplay[24]{};
    float SpectrumPeaks[24]{};
    float ClassNormTarget[4]{};
    float ClassNormDisplay[4]{};
    int32 NodeVoteState[7]{}; // 0: OUTLIER (grey), 1: INLIER (green), 2: CLUTTER (orange)
    FString NodeVoteClass[7]{};
    float NodeVoteConf[7]{};
    float NodeWaveTarget[7][32]{};
    float NodeWaveDisplay[7][32]{};
    TArray<FVector> InboundRoute;
    TArray<double> InboundTimes;
    bool bLocated = false;
    bool bSightlines = false;
    bool bCaptureHud = false;
    bool bCaptureSightline = false;
    bool bCaptureHemisphere = false;
    bool bHemisphereOnly = false;
    bool bInbound = false;
    bool bScopeExpanded = false;
    bool bAerial = false;
    bool bCaptureDemo = false;
    bool bDemoCycle = false;
    int32 FlightEpoch = 0;
    int32 FirstFlightSeq = 0;
    double FlightStarted = 0;
    double FlightSpeedMps = 0;
    double InboundEta = 0;
    double ScopeErrorDeg = -1;
    double Started = 0;
    double LastFrame = -100;
    double NextReverb = 0;
    double SightlineToggleTime = 0;
    double CaptureReadyAt = 0;
    FVector SentSources[8]{};
    int32 Sent = -1;
    int32 Received = -1;
};

UCLASS()
class ABenchmarkMode : public AGameModeBase
{
    GENERATED_BODY()
public:
    ABenchmarkMode();
};
