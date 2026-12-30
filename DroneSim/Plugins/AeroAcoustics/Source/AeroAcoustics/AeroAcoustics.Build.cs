using UnrealBuildTool;
public class AeroAcoustics : ModuleRules
{
    public AeroAcoustics(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PrivateDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "InputCore", "Sockets", "Networking", "Json", "SlateCore"
        });
    }
}
