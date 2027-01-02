require bpl 2
accept destination as path prompt 'Destination tier'
accept components as choice 'Core' or 'Core with examples' prompt 'Components' default 'Core'
accept verify_only as switch

plan installation
    install package 'core' into value destination
    if value components equals 'Core with examples'
        install package 'examples' into value destination
    end
end
verify plan installation
if value verify_only
    emit 'verified'
    exit 0
end
review plan installation as decision
if value decision equals 'verify only'
    emit 'verified'
    exit 0
end
if value decision equals 'install'
    attempt
        apply reviewed plan installation
    on failure as problem
        message error value problem.message
        rethrow
    always
        close plan installation
    end
otherwise
    cancel
end
