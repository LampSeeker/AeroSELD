#include "AcousticBenchmark.h"

#include "Algo/BinarySearch.h"
#include "Camera/CameraActor.h"
#include "Camera/CameraComponent.h"
#include "Components/AudioComponent.h"
#include "Components/CapsuleComponent.h"
#include "Components/InputComponent.h"
#include "Components/StaticMeshComponent.h"
#include "DrawDebugHelpers.h"
#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/StaticMeshActor.h"
#include "EngineUtils.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "Kismet/GameplayStatics.h"
#include "Misc/CommandLine.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Networking.h"
#include "Serialization/JsonSerializer.h"
#include "Sound/ReverbEffect.h"
#include "Sound/SoundWaveProcedural.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, AeroAcoustics)

namespace
{
constexpr int32 Rate = 16000;
constexpr double SampleInterval = .2;
const TCHAR* Names[] = {TEXT("West"), TEXT("North"), TEXT("East")};
const FLinearColor Colors[] = {{.29f, .87f, 1}, {1, .74f, .28f}, {.75f, .94f, .48f}};
const FVector Waypoints[] = {{800,-1900,2300}, {2600,-1200,2700}, {2600,900,2400}, {500,1300,2000}};
constexpr double FlightLeg = 14;
constexpr double SpeedOfSoundMps = 343;
// Keeps the 1.4 km route and all seven masts in frame, clear of terrain and of the expanded radar.
const FVector AerialLocation(13100, 109200, 95000);
const FRotator AerialRotation(-40.1, -94.7, 0);
constexpr float AerialFov = 77;
constexpr double DemoWarmup = 15;
const TCHAR* NetworkIds[] = {TEXT("C"), TEXT("N1"), TEXT("N2"), TEXT("N3"), TEXT("N4"), TEXT("N5"), TEXT("N6")};

FVector FlightPosition(double Seconds)
{
    const double Leg = Seconds / FlightLeg;
    const int32 Index = FMath::FloorToInt(Leg) % UE_ARRAY_COUNT(Waypoints);
    const double Alpha = FMath::SmoothStep(0., 1., Leg - FMath::FloorToDouble(Leg));
    return FMath::Lerp(Waypoints[Index], Waypoints[(Index + 1) % UE_ARRAY_COUNT(Waypoints)], Alpha);
}

TArray<TSharedPtr<FJsonValue>> JsonVector(const FVector& Point)
{
    return {MakeShared<FJsonValueNumber>(Point.X), MakeShared<FJsonValueNumber>(Point.Y),
            MakeShared<FJsonValueNumber>(Point.Z)};
}

bool ReadVector(const TArray<TSharedPtr<FJsonValue>>& Values, FVector& Point)
{
    return Values.Num() == 3 && Values[0]->TryGetNumber(Point.X)
        && Values[1]->TryGetNumber(Point.Y) && Values[2]->TryGetNumber(Point.Z)
        && !Point.ContainsNaN();
}
}

ABenchmarkWalker::ABenchmarkWalker()
{
    auto* Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("Eyes"));
    Camera->SetupAttachment(GetCapsuleComponent());
    Camera->SetRelativeLocation(FVector(0, 0, 64));
    Camera->bUsePawnControlRotation = true;
    Camera->SetFieldOfView(100);
    Camera->PostProcessSettings.bOverride_MotionBlurAmount = true;
    Camera->PostProcessSettings.MotionBlurAmount = 0;
    GetCharacterMovement()->MaxWalkSpeed = 500;
}

void ABenchmarkWalker::SetupPlayerInputComponent(UInputComponent* Input)
{
    Super::SetupPlayerInputComponent(Input);
    Input->BindAxisKey(EKeys::MouseX, this, &ABenchmarkWalker::MouseYaw);
    Input->BindAxisKey(EKeys::MouseY, this, &ABenchmarkWalker::MousePitch);

    Input->BindKey(EKeys::SpaceBar, IE_Pressed, this, &ABenchmarkWalker::Jump);
    Input->BindKey(EKeys::SpaceBar, IE_Released, this, &ABenchmarkWalker::StopJumping);
}

void ABenchmarkWalker::Tick(float Delta)
{
    Super::Tick(Delta);
    const auto* PC = Cast<APlayerController>(Controller);
    if (!PC) return;
    const FVector Facing = FRotator(0, PC->GetControlRotation().Yaw, 0).Vector();
    AddMovementInput(Facing, PC->IsInputKeyDown(EKeys::W) - PC->IsInputKeyDown(EKeys::S));
    AddMovementInput(FVector::CrossProduct(FVector::UpVector, Facing),
                     PC->IsInputKeyDown(EKeys::D) - PC->IsInputKeyDown(EKeys::A));
}
void ABenchmarkWalker::MouseYaw(float Value) { AddControllerYawInput(Value); }
void ABenchmarkWalker::MousePitch(float Value) { AddControllerPitchInput(-Value); }

ABenchmarkMode::ABenchmarkMode()
{
    DefaultPawnClass = ABenchmarkWalker::StaticClass();
    HUDClass = ABenchmarkHUD::StaticClass();
}

void ABenchmarkHUD::BeginPlay()
{
    Super::BeginPlay();
    if (!PlayerOwner || !PlayerOwner->IsLocalController()) return;
    FParse::Value(FCommandLine::Get(), TEXT("AeroCaptureDir="), CaptureDir);
    bHemisphereOnly = FParse::Param(FCommandLine::Get(), TEXT("AeroCaptureHemisphere"));
    bCaptureDemo = FParse::Param(FCommandLine::Get(), TEXT("AeroCaptureDemo"));
    Started = GetWorld()->GetTimeSeconds();
    FlightStarted = Started;
    Session = FGuid::NewGuid().ToString(EGuidFormats::DigitsWithHyphensLower);
    Heads.SetNum(3);
    for (TActorIterator<AStaticMeshActor> Actor(GetWorld()); Actor; ++Actor)
    {
        auto* Mesh = Actor->GetStaticMeshComponent();
        if (!Mesh->GetStaticMesh()) continue;
        const FName Asset = Mesh->GetStaticMesh()->GetFName();
        if (Asset == TEXT("SM_FOB_PTZHead"))
        {
            for (int32 Index = 0; Index < 3; ++Index)
            {
                const FName Tag(*FString::Printf(TEXT("PTZ_%s"), Names[Index]));
                if (Actor->ActorHasTag(Tag))
                {
                    Heads[Index] = *Actor;
                    Origins[Index] = Actor->GetActorLocation();
                    Mesh->SetMobility(EComponentMobility::Movable);
                    UE_LOG(LogTemp, Display, TEXT("AeroSELD %s at %s"), Names[Index], *Origins[Index].ToString());
                }
            }
        }
        if (Asset == TEXT("SM_Radar"))
        {
            Radar = *Actor;
            Mesh->SetMobility(EComponentMobility::Movable);
            UE_LOG(LogTemp, Display, TEXT("AeroSELD TrackingRadar at %s"), *Actor->GetActorLocation().ToString());
        }
    }
    bNetworkReady = LoadNetworkPlan();
    if (!bNetworkReady) UE_LOG(LogTemp, Error, TEXT("AeroSELD could not load the 3 km network plan"));
    StartFlight();
    if (bCaptureDemo) SetAerial(true);
    if (Heads.Contains(nullptr) || !Radar)
    {
        Mode = TEXT("FOB ACTORS MISSING");
        UE_LOG(LogTemp, Error, TEXT("AeroSELD needs the three tagged PTZ heads and SM_Radar"));
        return;
    }
    int32 Port = 50050;
    FParse::Value(FCommandLine::Get(), TEXT("AeroPort="), Port);
    Socket = FUdpSocketBuilder(TEXT("AeroSELD")).AsNonBlocking().BoundToAddress(FIPv4Address::InternalLoopback);
    Bridge = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->CreateInternetAddr();
    Bridge->SetIp(FIPv4Address::InternalLoopback.Value);
    Bridge->SetPort(Port);
    if (Socket && !Socket->Connect(*Bridge))
    {
        ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->DestroySocket(Socket);
        Socket = nullptr;
    }
    Mode = Socket ? TEXT("WAITING FOR BRIDGE") : TEXT("UDP UNAVAILABLE");
}

bool ABenchmarkHUD::LoadNetworkPlan()
{
    FString Path, Contents;
    TSharedPtr<FJsonObject> Plan;
    const TSharedPtr<FJsonObject>* Nodes = nullptr;
    const TArray<TSharedPtr<FJsonValue>>* Route = nullptr;
    if (!FParse::Value(FCommandLine::Get(), TEXT("AeroNetworkPlan="), Path)
        || !FFileHelper::LoadFileToString(Contents, *Path)
        || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Contents), Plan)
        || !Plan || !Plan->TryGetObjectField(TEXT("nodes_m"), Nodes)
        || !Plan->TryGetArrayField(TEXT("route_m"), Route) || Route->Num() != 141) return false;

    TArray<AActor*> Landscapes;
    for (TActorIterator<AActor> It(GetWorld()); It; ++It)
        if (It->GetClass()->GetName().StartsWith(TEXT("Landscape"))) Landscapes.Add(*It);
    auto Ground = [&Landscapes](const FVector& At, double Fallback)
    {
        for (const auto* Landscape : Landscapes)
        {
            FHitResult Hit;
            if (Landscape->ActorLineTraceSingle(Hit, FVector(At.X, At.Y, 60000), FVector(At.X, At.Y, -5000),
                ECC_Visibility, FCollisionQueryParams::DefaultQueryParam)) return Hit.ImpactPoint.Z;
        }
        return Fallback;
    };

    FVector Seats[7];
    for (int32 I = 0; I < 7; ++I)
    {
        const TArray<TSharedPtr<FJsonValue>>* Location = nullptr;
        if (!(*Nodes)->TryGetArrayField(NetworkIds[I], Location) || !ReadVector(*Location, Seats[I])) return false;
        Seats[I] *= 100;
        Seats[I].Z = Ground(Seats[I], Seats[I].Z);
    }
    for (const auto& Value : *Route)
    {
        FVector Point;
        const TArray<TSharedPtr<FJsonValue>>* XYZ = nullptr;
        if (!Value->TryGetArray(XYZ) || !ReadVector(*XYZ, Point)) return false;
        Point *= 100;
        const int32 I = InboundRoute.Num();
        if (I >= 60 && I <= 110) Point.Z = Ground(Point, Point.Z - 4500) + 4500;
        InboundRoute.Add(Point);
    }
    InboundTimes.Add(0);
    double Clearance = TNumericLimits<double>::Max();
    for (int32 I = 0; I < InboundRoute.Num(); ++I)
    {
        auto& Point = InboundRoute[I];
        if (I < 60) Point.Z = FMath::Lerp(22000., InboundRoute[60].Z, I / 60.);
        if (I > 110) Point.Z = FMath::Lerp(InboundRoute[110].Z, 2500., (I - 110) / 30.);
        Clearance = FMath::Min(Clearance, Point.Z - Ground(Point, Point.Z - 4500));
        if (I > 0)
            InboundTimes.Add(InboundTimes.Last() + FVector::Dist(Point, InboundRoute[I - 1]) / (I <= 60 ? 2800. : 3000.));
    }
    UE_LOG(LogTemp, Display, TEXT("AeroSELD route %.2fs minimum sampled terrain clearance %.2fm"),
        InboundTimes.Last(), Clearance / 100);
    if (Clearance < 1500) return false;

    auto* Mast = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/FOB/Codex/SM_FOB_SensorMast.SM_FOB_SensorMast"));
    auto* PTZ = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/FOB/Codex/SM_FOB_PTZHead.SM_FOB_PTZHead"));
    if (!Mast || !PTZ) return false;
    auto Place = [this](UStaticMesh* Asset, const FVector& At, FName Tag)
    {
        auto* Actor = GetWorld()->SpawnActor<AStaticMeshActor>(At, FRotator::ZeroRotator);
        auto* Component = Actor->GetStaticMeshComponent();
        Component->SetMobility(EComponentMobility::Movable);
        Component->SetStaticMesh(Asset);
        Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Actor->Tags.Add(Tag);
        return Actor;
    };
    for (int32 I = 0; I < 7; ++I)
    {
        NetworkOrigins[I] = Seats[I] + FVector(0, 0, 830);
        const FName Tag(NetworkIds[I]);
        NetworkMasts.Add(Place(Mast, Seats[I], Tag));
        NetworkHeads.Add(Place(PTZ, NetworkOrigins[I], Tag));
        UE_LOG(LogTemp, Display, TEXT("AeroSELD network node %s at %s"), NetworkIds[I], *NetworkOrigins[I].ToString());
    }
    return true;
}

int32 ABenchmarkHUD::NetworkCoverage(const FVector& Point) const
{
    int32 Count = 0;
    for (const FVector& Origin : NetworkOrigins)
        Count += Point.Z >= Origin.Z && FVector::DistSquared(Point, Origin) <= FMath::Square(55000.);
    return Count;
}

void ABenchmarkHUD::ApplyNetworkFrame(const FJsonObject& Frame, const FVector& SourceAtSample)
{
    bNetworkLocated = false;
    for (int32 I = 0; I < 7; ++I) NetworkValid[I] = NetworkInlier[I] = false;
    const TSharedPtr<FJsonObject>* Network = nullptr;
    const TSharedPtr<FJsonObject>* Bearings = nullptr;
    if (!bNetworkReady || !Frame.TryGetObjectField(TEXT("network"), Network)
        || !(*Network)->TryGetObjectField(TEXT("bearings"), Bearings)) return;

    const TArray<TSharedPtr<FJsonValue>>* Inliers = nullptr;
    (*Network)->TryGetArrayField(TEXT("inliers"), Inliers);
    int32 Count = 0;
    int32 Observed = 0;
    for (int32 I = 0; I < 7; ++I)
    {
        const TSharedPtr<FJsonObject>* Bearing = nullptr;
        double AZ = 0, EL = 0;
        NetworkValid[I] = (*Bearings)->TryGetObjectField(NetworkIds[I], Bearing)
            && (*Bearing)->TryGetNumberField(TEXT("azimuth_deg"), AZ) && AZ >= 0 && AZ < 360
            && (*Bearing)->TryGetNumberField(TEXT("elevation_deg"), EL) && FMath::Abs(EL) <= 90;
        if (!NetworkValid[I]) continue;
        ++Observed;
        NetworkDirections[I] = FRotator(EL, -AZ, 0).Vector();
        NetworkInlier[I] = Inliers && Inliers->ContainsByPredicate([I](const auto& Value)
        {
            return Value->AsString() == NetworkIds[I];
        });
        Count += NetworkInlier[I];
    }
    const TArray<TSharedPtr<FJsonValue>>* Fix = nullptr;
    const TArray<TSharedPtr<FJsonValue>>* Baseline = nullptr;
    FVector BaselinePoint;
    bNetworkLocated = Count >= 2 && (*Network)->TryGetArrayField(TEXT("fix_cm"), Fix)
        && ReadVector(*Fix, NetworkEstimate);
    if (bNetworkLocated && bInbound) PassFixes.Add(NetworkEstimate);
    const bool bBaseline = (*Network)->TryGetArrayField(TEXT("baseline_fix_cm"), Baseline)
        && ReadVector(*Baseline, BaselinePoint);
    if (bInbound && Observed > 0)
        UE_LOG(LogTemp, Display, TEXT("AeroSELD compare pass=%d seq=%d dist_m=%.3f err7_m=%.3f err3_m=%.3f nodes=%d overlap=%d"),
            FlightEpoch, Received, SourceAtSample.Size2D()/100,
            bNetworkLocated ? FVector::Dist(NetworkEstimate, SourceAtSample)/100 : -1,
            bBaseline ? FVector::Dist(BaselinePoint, SourceAtSample)/100 : -1,
            Count, NetworkCoverage(SourceAtSample));
}

void ABenchmarkHUD::StartFlight()
{
    auto* Mesh = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/FOB/Codex/SM_FOB_TargetDrone.SM_FOB_TargetDrone"));
    if (!Mesh) return;
    auto* Target = GetWorld()->SpawnActor<AStaticMeshActor>(FlightPosition(0), FRotator::ZeroRotator);
    auto* Component = Target->GetStaticMeshComponent();
    Component->SetMobility(EComponentMobility::Movable);
    Component->SetStaticMesh(Mesh);
    Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Drone = Target;
    Drone->Tags.Add(TEXT("SRC-01"));
    if (APawn* Pawn = PlayerOwner->GetPawn())
    {
        const FRotator Look = (Drone->GetActorLocation() - Pawn->GetPawnViewLocation()).Rotation();
        PlayerOwner->SetControlRotation(Look);
    }
    StartAudio();
}

void ABenchmarkHUD::StartAudio()
{
    Rotor = NewObject<USoundWaveProcedural>(Drone);
    Rotor->SetSampleRate(Rate);
    Rotor->NumChannels = 1;
    Rotor->Duration = INDEFINITELY_LOOPING_DURATION;
    Rotor->VirtualizationMode = EVirtualizationMode::PlayWhenSilent;
    RotorLoop.SetNum(Rate);
    for (int32 Sample = 0; Sample < Rate; ++Sample)
    {
        double Amplitude = .23 * Noise.FRandRange(-1, 1);
        for (int32 Harmonic = 1; Harmonic <= 22; ++Harmonic)
        {
            Amplitude += FMath::Sin(2 * PI * 137 * Harmonic * Sample / Rate + .4 * Harmonic) / Harmonic;
        }
        RotorLoop[Sample] = int16(FMath::Clamp(Amplitude * 8500., -32000., 32000.));
    }
    Audio = NewObject<UAudioComponent>(Drone);
    Drone->AddInstanceComponent(Audio);
    Audio->SetupAttachment(Drone->GetRootComponent());
    Audio->bAutoActivate = false;
    Audio->bOverrideAttenuation = true;
    auto& Settings = Audio->AttenuationOverrides;
    Settings.bAttenuate = Settings.bSpatialize = Settings.bEnableOcclusion = true;
    Settings.bUseComplexCollisionForOcclusion = true;
    Settings.OcclusionTraceChannel = ECC_Visibility;
    Settings.OcclusionLowPassFilterFrequency = 850;
    Settings.OcclusionVolumeAttenuation = .42f;
    Settings.OcclusionInterpolationTime = .2f;
    Settings.AttenuationShapeExtents = FVector(450, 0, 0);
    Settings.FalloffDistance = 150000 - Settings.AttenuationShapeExtents.X;
    Settings.DistanceAlgorithm = EAttenuationDistanceModel::Custom;
    auto* Gain = Settings.CustomAttenuationCurve.GetRichCurve();
    Gain->AddKey(0, 1);
    Gain->AddKey(float((12000 - 450) / Settings.FalloffDistance), .36f);
    Gain->AddKey(float((30000 - 450) / Settings.FalloffDistance), .12f);
    Gain->AddKey(float((60000 - 450) / Settings.FalloffDistance), .045f);
    Gain->AddKey(float((100000 - 450) / Settings.FalloffDistance), .015f);
    Gain->AddKey(float((140000 - 450) / Settings.FalloffDistance), .0075f);
    Gain->AddKey(1, 0);
    Settings.bAttenuateWithLPF = true;
    Settings.bEnableLogFrequencyScaling = true;
    Settings.LPFRadiusMin = 6000;
    Settings.LPFRadiusMax = 150000;
    Settings.LPFFrequencyAtMin = 7800;
    Settings.LPFFrequencyAtMax = 450;
    Settings.bEnableReverbSend = true;
    Settings.ReverbDistanceMin = 500;
    Settings.ReverbDistanceMax = 9500;
    Settings.ReverbWetLevelMin = .12f;
    Settings.ReverbWetLevelMax = .45f;
    Audio->SetSound(Rotor);
    Audio->RegisterComponent();
    Rotor->QueueAudio(reinterpret_cast<const uint8*>(RotorLoop.GetData()), Rate * sizeof(int16));
    Audio->Play();

    Reverb = NewObject<UReverbEffect>(this);
    Reverb->DecayTime = 1.35f;
    Reverb->ReflectionsGain = .45f;
    Reverb->ReflectionsDelay = .045f;
    Reverb->LateDelay = .055f;
    Reverb->GainHF = .65f;
}

void ABenchmarkHUD::EndPlay(const EEndPlayReason::Type Reason)
{
    if (Socket)
    {
        ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->DestroySocket(Socket);
        Socket = nullptr;
    }
    if (IsValid(Aerial.Get())) Aerial->Destroy();
    if (Reverb) UGameplayStatics::DeactivateReverbEffect(this, TEXT("FOB"));
    if (Drone) Drone->Destroy();
    for (const auto& Actor : NetworkHeads) if (IsValid(Actor.Get())) Actor->Destroy();
    for (const auto& Actor : NetworkMasts) if (IsValid(Actor.Get())) Actor->Destroy();
    Super::EndPlay(Reason);
}

void ABenchmarkHUD::Tick(float Delta)
{
    Super::Tick(Delta);
    if (!Drone) return;
    const double Now = GetWorld()->GetTimeSeconds();
    const double Time = Now - Started;
    UpdateFlight(Now, Delta);
    if (PlayerOwner->WasInputKeyJustPressed(EKeys::R))
    {
        bScopeExpanded = !bScopeExpanded;
        UE_LOG(LogTemp, Display, TEXT("AeroSELD hemisphere %s"), bScopeExpanded ? TEXT("expanded") : TEXT("compact"));
    }
    if (PlayerOwner->WasInputKeyJustPressed(EKeys::Three)) SetAerial(!bAerial);
    if (Rotor && Rotor->GetAvailableAudioByteCount() < Rate * sizeof(int16))
    {
        Rotor->QueueAudio(reinterpret_cast<const uint8*>(RotorLoop.GetData()), Rate * sizeof(int16));
    }
    if (Reverb && PlayerOwner->PlayerCameraManager && Now >= NextReverb)
    {
        NextReverb = Now + .5;
        const FVector Listener = PlayerOwner->PlayerCameraManager->GetCameraLocation();
        int32 Walls = 0;
        for (const FVector Direction : {FVector::ForwardVector, -FVector::ForwardVector,
                                       FVector::RightVector, -FVector::RightVector})
        {
            FCollisionQueryParams Query;
            Query.AddIgnoredActor(PlayerOwner->GetPawn());
            Walls += GetWorld()->LineTraceTestByChannel(Listener, Listener + 1600 * Direction,
                                                        ECC_Visibility, Query);
        }
        UGameplayStatics::ActivateReverbEffect(this, Reverb, TEXT("FOB"), 1, .35f + .12f * Walls, .4f);
    }

    if (PlayerOwner->WasInputKeyJustPressed(EKeys::V))
    {
        bSightlines = !bSightlines;
        SightlineToggleTime = Now;
        UE_LOG(LogTemp, Display, TEXT("AeroSELD sightlines %s"), bSightlines ? TEXT("ON") : TEXT("OFF"));
    }
    if (!Socket) return;
    const int32 Seq = FMath::FloorToInt(Time / SampleInterval);
    if (Seq > Sent) SendScene(Seq);
    ReadFrames();
    if (Now - LastFrame < (bNetworkReady ? 2.0 : 1.25))
    {
        for (int32 I = 0; I < 3; ++I)
        {
            if (!Valid[I]) continue;
            const FQuat Aim = Directions[I].Rotation().Quaternion() * FRotator(0, 90, 0).Quaternion();
            Heads[I]->SetActorRotation(FMath::QInterpTo(Heads[I]->GetActorQuat(), Aim, Delta, 8));
        }
        if (bLocated && !bNetworkLocated)
        {
            const FQuat Aim = (Estimate - Radar->GetActorLocation()).Rotation().Quaternion();
            Radar->SetActorRotation(FMath::QInterpTo(Radar->GetActorQuat(), Aim, Delta, 7));
        }
        if (bLocated && bSightlines) DrawSightlines();
        for (int32 I = 0; bNetworkReady && I < 7; ++I)
        {
            if (!NetworkValid[I] || !NetworkInlier[I]) continue;
            const FQuat Aim = NetworkDirections[I].Rotation().Quaternion() * FRotator(0, 90, 0).Quaternion();
            auto* Head = NetworkHeads[I].Get();
            Head->SetActorRotation(FMath::QInterpTo(Head->GetActorQuat(), Aim, Delta, 8));
        }
        if (bNetworkLocated)
        {
            const FQuat Aim = (NetworkEstimate - Radar->GetActorLocation()).Rotation().Quaternion();
            Radar->SetActorRotation(FMath::QInterpTo(Radar->GetActorQuat(), Aim, Delta, 7));
        }
    }
    CaptureCheck();
}

void ABenchmarkHUD::SetAerial(bool bOn)
{
    if (!Aerial)
    {
        Aerial = GetWorld()->SpawnActor<ACameraActor>(AerialLocation, AerialRotation);
        Aerial->GetCameraComponent()->SetFieldOfView(AerialFov);
        Aerial->GetCameraComponent()->SetConstraintAspectRatio(false);
        auto& Look = Aerial->GetCameraComponent()->PostProcessSettings;
        Look.bOverride_MotionBlurAmount = Look.bOverride_ColorGain = Look.bOverride_ColorOffset = true;
        Look.MotionBlurAmount = 0;
        // Subtract part of the haze that a kilometre of air adds, then restore brightness.
        Look.ColorOffset = FVector4(-.034, -.030, -.026, 0);
        Look.ColorGain = FVector4(1.6, 1.65, 1.7, 1);
    }
    bAerial = bScopeExpanded = bOn;
    PlayerOwner->SetIgnoreMoveInput(bOn);
    PlayerOwner->SetIgnoreLookInput(bOn);
    PlayerOwner->SetViewTarget(bOn ? static_cast<AActor*>(Aerial.Get()) : PlayerOwner->GetPawn());
    UE_LOG(LogTemp, Display, TEXT("AeroSELD aerial view %s"), bOn ? TEXT("ON") : TEXT("OFF"));
}

void ABenchmarkHUD::UpdateFlight(double Now, float Delta)
{
    const double InboundDuration = InboundTimes.IsEmpty() ? 0 : InboundTimes.Last();
    const bool bWantsInbound = bNetworkReady && (PlayerOwner->WasInputKeyJustPressed(EKeys::Two)
        || (bCaptureDemo && Received >= 0 && Now - Started >= DemoWarmup)
        || (bInbound && !PlayerOwner->WasInputKeyJustPressed(EKeys::One)));
    const bool bSwitch = bWantsInbound != bInbound;
    const bool bRepeat = bInbound && Now - FlightStarted >= InboundDuration;
    if (bSwitch || bRepeat)
    {
        bInbound = bWantsInbound;
        FlightStarted = bSwitch ? Now : FlightStarted + InboundDuration;
        ++FlightEpoch;
        if (bCaptureDemo && FlightEpoch > 1) PlayerOwner->ConsoleCommand(TEXT("quit"));
        FirstFlightSeq = FMath::Max(Sent + 1, FMath::FloorToInt((Now - Started) / SampleInterval));
        ScopeTrail.Reset();
        PassFixes.Reset();
        LastFrame = -100;
        bLocated = false;
        bNetworkLocated = false;
        CaptureReadyAt = 0;
        UE_LOG(LogTemp, Display, TEXT("AeroSELD flight mode=%d pass=%d duration=%.3f"), bInbound ? 2 : 1, FlightEpoch, InboundDuration);
    }

    const double Elapsed = Now - FlightStarted;
    FVector Position, Velocity;
    if (bInbound)
    {
        const int32 Segment = FMath::Clamp(Algo::UpperBound(InboundTimes, Elapsed) - 1, 0, InboundTimes.Num() - 2);
        const double Span = InboundTimes[Segment + 1] - InboundTimes[Segment];
        Velocity = (InboundRoute[Segment + 1] - InboundRoute[Segment]) / Span;
        Position = InboundRoute[Segment] + Velocity * (Elapsed - InboundTimes[Segment]);
    }
    else
    {
        Position = FlightPosition(Elapsed);
        const double Previous = FMath::Max(0., Elapsed - .025);
        Velocity = (FlightPosition(Elapsed + .025) - FlightPosition(Previous)) / (Elapsed + .025 - Previous);
    }
    const FRotator Heading = bInbound ? Velocity.Rotation() : (FlightPosition(Elapsed + .1) - Position).Rotation();
    Drone->SetActorLocationAndRotation(Position, Heading);
    FlightSpeedMps = Velocity.Size() / 100;
    InboundEta = bInbound ? FMath::Max(0., InboundDuration - Elapsed) : 0;
    ScopeTrail.RemoveAll([Now](const FScopeTrailPoint& Point) { return Now - Point.Time > 3.; });
    if (ScopeTrail.IsEmpty() || Now - ScopeTrail.Last().Time >= .05) ScopeTrail.Add({Position, Now});

    if (Audio && PlayerOwner->PlayerCameraManager)
    {
        const FVector Listener = PlayerOwner->PlayerCameraManager->GetCameraLocation();
        const FVector ToListener = Listener - Position;
        const double ClosingMps = FVector::DotProduct(Velocity, ToListener.GetSafeNormal()) / 100;
        const float Pitch = bInbound ? float(SpeedOfSoundMps / (SpeedOfSoundMps - ClosingMps)) : 1.f;
        const float Gain = bInbound ? float(FMath::GetMappedRangeValueClamped(
            FVector2D(18000, 3500), FVector2D(1.15, 1.85), ToListener.Size())) : 1.f;
        Audio->SetPitchMultiplier(FMath::FInterpTo(Audio->PitchMultiplier, Pitch, Delta, 10.f));
        Audio->SetVolumeMultiplier(FMath::FInterpTo(Audio->VolumeMultiplier, Gain, Delta, 8.f));
    }
}

void ABenchmarkHUD::SendScene(int32 Seq)
{
    Sent = Seq;
    auto Frame = MakeShared<FJsonObject>();
    auto Sensors = MakeShared<FJsonObject>();
    for (int32 I = 0; I < 3; ++I) Sensors->SetArrayField(Names[I], JsonVector(Origins[I]));
    const FVector Source = Drone->GetActorLocation();
    SentSources[Seq % UE_ARRAY_COUNT(SentSources)] = Source;
    // Use the local courtyard datum as the horizontal image-source reflector.
    Frame->SetNumberField(TEXT("ground_z_cm"), 0);
    Frame->SetNumberField(TEXT("v"), 2);
    Frame->SetStringField(TEXT("type"), TEXT("scene"));
    Frame->SetStringField(TEXT("session"), Session);
    Frame->SetNumberField(TEXT("seq"), Seq);
    Frame->SetNumberField(TEXT("flight_epoch"), FlightEpoch);
    Frame->SetArrayField(TEXT("source_cm"), JsonVector(Source));
    Frame->SetObjectField(TEXT("sensors_cm"), Sensors);
    if (bNetworkReady)
    {
        auto Network = MakeShared<FJsonObject>();
        for (int32 I = 0; I < 7; ++I) Network->SetArrayField(NetworkIds[I], JsonVector(NetworkOrigins[I]));
        Frame->SetObjectField(TEXT("network_cm"), Network);
    }
    FString Wire;
    FJsonSerializer::Serialize(Frame, TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Wire));
    const FTCHARToUTF8 Bytes(*Wire);
    int32 SentBytes;
    Socket->Send(reinterpret_cast<const uint8*>(Bytes.Get()), Bytes.Length(), SentBytes);
}

void ABenchmarkHUD::ReadFrames()
{
    for (int32 Count = 0; Count < 32; ++Count)
    {
        uint8 Buffer[4098];
        int32 Size;
        if (!Socket->Recv(Buffer, 4097, Size)) break;
        if (Size < 1 || Size > 4096) continue;
        Buffer[Size] = 0;
        TSharedPtr<FJsonObject> Frame;
        if (FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(FString(UTF8_TO_TCHAR(Buffer))), Frame)
            && Frame && ApplyFrame(*Frame))
        {
            LastFrame = GetWorld()->GetTimeSeconds();
        }
    }
}

bool ABenchmarkHUD::ApplyFrame(const FJsonObject& Frame)
{
    double Version, Seq;
    FString Type, Token, NewMode;
    const TSharedPtr<FJsonObject>* Bearings;
    if (!Frame.TryGetNumberField(TEXT("v"), Version) || Version != 2
        || !Frame.TryGetStringField(TEXT("type"), Type) || Type != TEXT("doa")
        || !Frame.TryGetStringField(TEXT("session"), Token) || Token != Session
        || !Frame.TryGetNumberField(TEXT("seq"), Seq) || !FMath::IsFinite(Seq)
        || Seq <= Received || Seq < FirstFlightSeq || Seq > Sent || Sent - Seq >= UE_ARRAY_COUNT(SentSources)
        || Seq != FMath::FloorToDouble(Seq)
        || !Frame.TryGetStringField(TEXT("mode"), NewMode) || NewMode.Len() > 24
        || !Frame.TryGetObjectField(TEXT("bearings"), Bearings)) return false;

    if (Received < 0) UE_LOG(LogTemp, Display, TEXT("AeroSELD received first v2 frame seq=%d"), int32(Seq));
    Received = int32(Seq);
    Mode = NewMode;
    const FVector SourceAtSample = SentSources[Received % UE_ARRAY_COUNT(SentSources)];
    ApplyNetworkFrame(Frame, SourceAtSample);
    const bool bSynthetic = Mode == TEXT("REFLECTION") || Mode == TEXT("DIRECT");
    double AngularErrors[3] = {-1, -1, -1};
    double ErrorSum = 0;
    int32 ErrorCount = 0;
    ScopeErrorDeg = -1;
    FVector Sum(0), Rows[3]{};
    int32 Good = 0;
    const FVector Center = (Origins[0] + Origins[1] + Origins[2]) / 3;
    for (int32 I = 0; I < 3; ++I)
    {
        const TSharedPtr<FJsonObject>* Bearing;
        Valid[I] = (*Bearings)->TryGetObjectField(Names[I], Bearing)
            && (*Bearing)->TryGetNumberField(TEXT("azimuth_deg"), Azimuth[I])
            && (*Bearing)->TryGetNumberField(TEXT("elevation_deg"), Elevation[I])
            && Azimuth[I] >= 0 && Azimuth[I] < 360 && FMath::Abs(Elevation[I]) <= 90;
        if (!Valid[I]) continue;
        ++Good;
        const FVector D = FRotator(Elevation[I], -Azimuth[I], 0).Vector();
        Directions[I] = D;
        if (bSynthetic)
        {
            const FVector Truth = (SourceAtSample - Origins[I]).GetSafeNormal();
            if (!Truth.IsNearlyZero())
            {
                AngularErrors[I] = FMath::RadiansToDegrees(FMath::Acos(
                    FMath::Clamp(FVector::DotProduct(Truth, D), -1., 1.)));
                ErrorSum += AngularErrors[I];
                ++ErrorCount;
            }
        }
        Rows[0] += FVector(1, 0, 0) - D.X * D;
        Rows[1] += FVector(0, 1, 0) - D.Y * D;
        Rows[2] += FVector(0, 0, 1) - D.Z * D;
        const FVector Offset = Origins[I] - Center;
        Sum += Offset - FVector::DotProduct(Offset, D) * D;
    }
    if (ErrorCount > 0)
    {
        ScopeErrorDeg = ErrorSum / ErrorCount;
        if (bInbound)
        {
            UE_LOG(LogTemp, Display, TEXT("AeroSELD inbound pass=%d seq=%d dist_m=%.3f doa_deg=%.3f,%.3f,%.3f"),
                FlightEpoch, Received, SourceAtSample.Size2D() / 100, AngularErrors[0], AngularErrors[1], AngularErrors[2]);
        }
    }
    const FVector C0 = FVector::CrossProduct(Rows[1], Rows[2]);
    const FVector C1 = FVector::CrossProduct(Rows[2], Rows[0]);
    const FVector C2 = FVector::CrossProduct(Rows[0], Rows[1]);
    const double Det = FVector::DotProduct(Rows[0], C0);
    bLocated = Good >= 2 && Det > .0001 * Good * Good * Good;
    if (!bLocated) return true;
    Estimate = Center + (Sum.X * C0 + Sum.Y * C1 + Sum.Z * C2) / Det;
    double SquaredResidual = 0;
    for (int32 I = 0; I < 3; ++I)
    {
        if (!Valid[I]) continue;
        const FVector Offset = Estimate - Origins[I];
        const double T = FVector::DotProduct(Offset, Directions[I]);
        bLocated &= T >= 0 && T <= 100000;
        SquaredResidual += (Offset - T * Directions[I]).SizeSquared();
    }
    bLocated &= SquaredResidual <= Good * FMath::Square(600.);
    if (bLocated && Received % 10 == 0 && bSynthetic)
    {
        UE_LOG(LogTemp, Display, TEXT("AeroSELD %s seq=%d W %.1f/%.1f N %.1f/%.1f E %.1f/%.1f error=%.2fm"),
            *Mode, Received, Azimuth[0], Elevation[0], Azimuth[1], Elevation[1], Azimuth[2], Elevation[2],
            FVector::Dist(Estimate, SourceAtSample) / 100);
    }
    return true;
}

void ABenchmarkHUD::DrawSightlines() const
{
    for (int32 I = 0; I < 3; ++I)
    {
        if (!Valid[I]) continue;
        const FVector Ray = Estimate - Origins[I];
        const double Length = Ray.Size();
        const FVector D = Ray.GetSafeNormal();
        for (double At = 0; At < Length; At += 175)
        {
            DrawDebugLine(GetWorld(), Origins[I] + At * D,
                Origins[I] + FMath::Min(At + 79, Length) * D, Colors[I].ToFColorSRGB(),
                false, -1, SDPG_Foreground, 4.0f);
        }
    }
}

void ABenchmarkHUD::DrawHUD()
{
    Super::DrawHUD();
    if (!Canvas || !PlayerOwner) return;
    const float Scale = FMath::Clamp(Canvas->ClipX / 1280.f, .55f, 1.8f);
    const bool bFresh = GetWorld()->GetTimeSeconds() - LastFrame < (bNetworkReady ? 2.0 : 1.25);
    // The compass would cover the far end of the route.
    if (bAerial) DrawAerialNodes(Scale, bFresh);
    else DrawCompass(Scale, bFresh);
    DrawSource(Scale);
    DrawHemisphere(Scale, bFresh);
}

void ABenchmarkHUD::DrawCompass(float S, bool bFresh)
{
    const float Width = 570 * S;
    const float Left = (Canvas->ClipX - Width) / 2;
    const float Top = 24 * S;
    const auto Ink = FLinearColor(.89f, .94f, 1);
    const auto Panel = FLinearColor(.018f, .032f, .047f, .89f);
    UFont* Font = GEngine->GetSmallFont();
    auto Text = [&](const FString& Value, float X, float Y, FLinearColor Color)
    {
        DrawText(Value, Color, Left + X * S, Top + Y * S, Font, S * 1.22f);
    };
    DrawRect(Panel, Left, Top, Width, 112 * S);
    Text(TEXT("AZIMUTH  /  WORLD"), 16, 8, Ink);
    const FString State = bFresh || Received < 0 ? Mode : TEXT("STREAM STALE");
    Text(State + (bSightlines ? TEXT("  |  V ON") : TEXT("  |  V OFF")), 390, 8, Ink);
    const float Start = 17;
    const float Span = 536;
    DrawLine(Left + Start*S, Top + 43*S, Left + (Start + Span)*S, Top + 43*S, Ink);
    for (int32 Angle = 0; Angle <= 360; Angle += 15)
    {
        const float X = Start + Span * Angle / 360;
        const bool Major = Angle % 90 == 0;
        DrawLine(Left + X*S, Top + 43*S, Left + X*S, Top + (Major ? 50 : 47)*S, Ink);
        if (Major) Text(FString::FromInt(Angle), X - (Angle == 360 ? 20 : 0), 53, Ink);
    }
    for (int32 I = 0; I < 3; ++I)
    {
        const bool Active = bFresh && Valid[I];
        if (Active)
        {
            const float X = Left + (Start + Span * Azimuth[I] / 360) * S;
            DrawRect(Colors[I], X - 1.5*S, Top + (28 + I*4)*S, 3*S, (15 - I*4)*S);
        }
        Text(Active ? FString::Printf(TEXT("%s   AZ %05.1f"), Names[I], Azimuth[I])
                    : FString::Printf(TEXT("%s   AZ --"), Names[I]), 17 + I*181, 81, Colors[I]);
    }
}

void ABenchmarkHUD::DrawSource(float S)
{
    if (!Drone) return;
    const FVector Position = Drone->GetActorLocation();
    FVector2D Pixel;
    if (!PlayerOwner->ProjectWorldLocationToScreen(Position, Pixel) || Pixel.X < 0 || Pixel.Y < 0
        || Pixel.X >= Canvas->ClipX || Pixel.Y >= Canvas->ClipY) return;
    if (!bAerial && Pixel.Y < 144 * S) return;
    FVector Eye;
    FRotator Look;
    PlayerOwner->GetPlayerViewPoint(Eye, Look);
    const FVector Offset = Position - Eye;
    const FRotator Direction = Offset.Rotation();
    const double Az = FMath::Fmod(360. - Direction.Yaw, 360.);
    const FLinearColor Amber(1, .81f, .43f);
    for (const float Sign : {-1.f, 1.f})
    {
        DrawLine(Pixel.X + Sign*11*S, Pixel.Y, Pixel.X + Sign*23*S, Pixel.Y, Amber, S);
        DrawLine(Pixel.X, Pixel.Y + Sign*11*S, Pixel.X, Pixel.Y + Sign*23*S, Amber, S);
    }
    if (bAerial)
    {
        // The airframe is under a pixel from here, so show a dot and the same 3 s trail as the radar.
        for (int32 I = 1; I < ScopeTrail.Num(); ++I)
        {
            FVector2D From, To;
            if (!PlayerOwner->ProjectWorldLocationToScreen(ScopeTrail[I - 1].Position, From)
                || !PlayerOwner->ProjectWorldLocationToScreen(ScopeTrail[I].Position, To)) continue;
            FLinearColor Tail = Amber;
            Tail.A = float(I) / ScopeTrail.Num();
            DrawLine(From.X, From.Y, To.X, To.Y, Tail, 2*S);
        }
        DrawRect(Amber, Pixel.X - 3*S, Pixel.Y - 3*S, 6*S, 6*S);
    }
    float X = FMath::Clamp(float(Pixel.X + 24*S), 8*S, Canvas->ClipX - 245*S);
    const float Y = FMath::Min(float(Pixel.Y + 20*S), Canvas->ClipY - 58*S);
    const FBox2D Scope = HemisphereBounds(S);
    if (X + 237*S > Scope.Min.X && Y + 48*S > Scope.Min.Y)
        X = FMath::Max(8.f*S, FMath::Min(float(Pixel.X - 261*S), float(Scope.Min.X - 245*S)));
    DrawRect(FLinearColor(.018f, .032f, .047f, .89f), X, Y, 237*S, 48*S);
    const TCHAR* Label = Mode == TEXT("RECORDED") || Mode == TEXT("REPLAY ENDED")
        ? TEXT("SRC-01   /   SIM FLIGHT") : TEXT("SRC-01   /   GROUND TRUTH");
    DrawText(Label, Amber, X + 9*S, Y + 5*S, GEngine->GetSmallFont(), S*1.15f);
    // Bearings from the aerial camera mean nothing; show the same base-centred distance as the radar.
    DrawText(bAerial ? FString::Printf(TEXT("DIST %.0f m   ALT %.0f m"), Position.Size2D()/100, Position.Z/100)
             : FString::Printf(TEXT("AZ %05.1f   EL %+.1f   DIST %.1f m"), Az, Direction.Pitch, Offset.Size()/100),
             FLinearColor::White, X + 9*S, Y + 24*S, GEngine->GetSmallFont(), S*1.15f);
}

void ABenchmarkHUD::CaptureCheck()
{
    if (CaptureDir.IsEmpty()) return;
    const double Now = GetWorld()->GetTimeSeconds();
    const bool bHudPending = !bHemisphereOnly && !bInbound && !bCaptureHud && !bSightlines;
    const bool bLinesPending = !bHemisphereOnly && !bInbound && bCaptureHud && !bCaptureSightline && bSightlines;
    const bool bHemispherePending = bInbound && !bCaptureHemisphere && Now - FlightStarted >= 3 && InboundEta > 1;
    const bool bHasCaptureData = bHemispherePending
        ? bNetworkLocated && NetworkCoverage(Drone->GetActorLocation()) >= 2 && NetworkCoverage(NetworkEstimate) >= 2
        : bLocated;
    if ((!bHudPending && !bLinesPending && !bHemispherePending) || !bHasCaptureData || Now - LastFrame > 1)
    {
        CaptureReadyAt = 0;
        return;
    }
    if (CaptureReadyAt == 0) CaptureReadyAt = Now + .4;
    if (APawn* Pawn = PlayerOwner->GetPawn())
        PlayerOwner->SetControlRotation((Drone->GetActorLocation() - Pawn->GetPawnViewLocation()).Rotation());
    if (Now < CaptureReadyAt || Now - SightlineToggleTime < .4) return;
    const TCHAR* File = bHemispherePending ? TEXT("doa_multi_hemisphere.png")
        : bHudPending ? TEXT("doa_live_hud.png") : TEXT("doa_live_sightline.png");
    bCaptureHud |= bHudPending;
    bCaptureSightline |= bLinesPending;
    bCaptureHemisphere |= bHemispherePending;
    CaptureReadyAt = 0;
    UE_LOG(LogTemp, Display, TEXT("AeroSELD capture %s camera=%s rotor_active=%d"), File,
        *PlayerOwner->PlayerCameraManager->GetCameraLocation().ToString(), Audio && Audio->IsPlaying());
    FScreenshotRequest::RequestScreenshot(FPaths::Combine(CaptureDir, File), false, false);
}
